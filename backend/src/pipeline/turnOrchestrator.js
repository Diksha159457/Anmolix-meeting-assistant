import crypto from "node:crypto";
import {
  COMMITMENT_REFUSAL,
  containsForbiddenCommitment,
} from "../llm/bedrockConverse.js";
import { formatAttributedSpeaker, normalizeRole } from "../rooms/roomManager.js";
import { SentenceStreamSplitter, normalizeForSpeech } from "../tts/textNormalizer.js";
import { TurnLatencyTracker } from "./latencyTracker.js";

function escapeRegExp(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function isAddressedToClone(text, wakeTrigger) {
  const trigger = (wakeTrigger || "").trim();
  if (!trigger) return false;
  const re = new RegExp(`(?<!\\w)${escapeRegExp(trigger)}(?!\\w)`, "i");
  return re.test(text || "");
}

export function stripWakeTrigger(text, wakeTrigger) {
  const trigger = (wakeTrigger || "").trim();
  if (!trigger) return (text || "").trim();
  const re = new RegExp(`(?<!\\w)${escapeRegExp(trigger)}(?!\\w)[,:\\-\\s]*`, "gi");
  return (text || "").replace(re, "").trim();
}

const FILLER_FRAGMENTS = new Set([
  "thank you",
  "thank you very much",
  "thanks",
  "thanks a lot",
  "we are",
  "you are",
  "they are",
  "i am",
  "it is",
  "okay",
  "ok",
  "yeah",
  "yes",
  "no",
  "nope",
  "hmm",
  "hm",
  "uh",
  "um",
  "ah",
  "oh",
  "you",
  "we",
  "bye",
  "goodbye",
  "hello",
  "hi",
  "hey",
  "sorry",
  "please",
  "wait",
  "one second",
  "good",
  "great",
  "right",
  "sure",
  "alright",
  "all right",
]);

const QUESTION_STARTERS = new Set([
  "what",
  "who",
  "where",
  "when",
  "why",
  "how",
  "is",
  "are",
  "can",
  "could",
  "do",
  "does",
  "did",
  "tell",
  "explain",
  "which",
  "kya",
  "kaise",
  "kaun",
  "kab",
  "kaha",
  "kyu",
]);

export function isIgnoredFillerFragment(
  text,
  { wakeTrigger = "", assistantAskedQuestion = false } = {}
) {
  const raw = (text || "").trim();
  if (!raw) return true;
  if (wakeTrigger && isAddressedToClone(raw, wakeTrigger)) return false;

  const normalized = raw
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();

  if (!normalized || normalized.length < 2) return true;
  if (FILLER_FRAGMENTS.has(normalized)) return true;

  const words = normalized.split(" ");
  if (words.length <= 2) {
    const looksLikeQuestion = raw.includes("?") || QUESTION_STARTERS.has(words[0]);
    if (!looksLikeQuestion && !assistantAskedQuestion) {
      return true;
    }
  }
  return false;
}

export class TurnOrchestrator {
  constructor({ config, retriever, responder, polly, store, cache = null }) {
    this.config = config;
    this.retriever = retriever;
    this.responder = responder;
    this.polly = polly;
    this.store = store;
    this.cache = cache;
  }

  async processTurn({
    meetingId,
    speaker = "User",
    speakerRole = "attendee",
    ownerName,
    text,
    language = "en",
    t0SpeechEndEpochMs,
    t1SttDoneEpochMs,
    sttMs,
    requireWakeWord,
    aiMuted = false,
    emit,
    abortSignal,
  }) {
    const cleanedText = (text || "").trim();
    if (!cleanedText) return null;

    const resolvedRole = normalizeRole(speakerRole);
    const attributedSpeaker = formatAttributedSpeaker(speaker, resolvedRole);
    const session = this.store.getOrCreateSession(meetingId, {
      ownerName: ownerName || this.config.ownerName,
    });
    if (ownerName && !session.ownerName) {
      session.ownerName = ownerName;
    }
    const resolvedOwner = ownerName || session.ownerName || this.config.ownerName;

    const wakeTrigger = `${resolvedOwner} AI`;
    const lastAnswer = session.qaTurns[session.qaTurns.length - 1]?.answer || "";
    const assistantAskedQuestion = lastAnswer.trim().endsWith("?");

    if (
      isIgnoredFillerFragment(cleanedText, {
        wakeTrigger,
        assistantAskedQuestion,
      })
    ) {
      emit({
        type: "transcript_ignored",
        reason: "short_filler_or_echo",
        speaker,
        text: cleanedText,
      });
      emit({
        type: "assistant_state",
        state: aiMuted ? "muted" : "listening",
        reason: "ignored_filler",
      });
      return null;
    }

    this.store.addUtterance(session.meetingId, {
      speaker,
      role: resolvedRole,
      attributedSpeaker,
      text: cleanedText,
      language,
    });

    if (aiMuted) {
      emit({
        type: "assistant_state",
        state: "muted",
        reason: "ai_muted",
      });
      return null;
    }

    const wakeEnabled = requireWakeWord ?? this.config.requireWakeWord;
    if (wakeEnabled && !isAddressedToClone(cleanedText, wakeTrigger)) {
      emit({
        type: "assistant_state",
        state: "listening",
        reason: "not_addressed",
      });
      return null;
    }

    const turnId = `turn-${crypto.randomBytes(4).toString("hex")}`;
    const tracker = new TurnLatencyTracker({
      turnId,
      t0SpeechEndEpochMs,
      t1SttDoneEpochMs,
      sttMs,
    });

    const aiSpeaker = `${resolvedOwner} AI`;
    const attributedAiSpeaker = formatAttributedSpeaker(aiSpeaker, "ai");

    emit({ type: "assistant_state", state: "thinking", turnId });

    const query = wakeEnabled
      ? stripWakeTrigger(cleanedText, wakeTrigger) || cleanedText
      : cleanedText;
    const kbVersion = this.retriever.kbVersion || "default";

    // Fast path: full normalized (kb_version + language + query) response cache hit
    const cachedTurn = this.cache?.getQueryResult({
      kbVersion,
      language,
      query,
    });
    if (cachedTurn) {
      tracker.mark("T2_kb_done");
      emit({
        type: "kb_context",
        turnId,
        source: cachedTurn.kbSource,
        chunks: cachedTurn.kbChunks,
      });
      tracker.mark("T3_llm_first_token");
      emit({
        type: "assistant_token",
        turnId,
        aiSpeaker,
        attributedSpeaker: attributedAiSpeaker,
        token: cachedTurn.answer,
      });
      tracker.mark("T4_first_sentence");
      tracker.mark("T5_tts_first_byte");
      tracker.mark("T6_tts_sentence_done");

      if (cachedTurn.audioChunks.length > 0) {
        tracker.mark("T7_audio_tx_start");
        emit({ type: "assistant_state", state: "speaking", turnId });
        for (const chunk of cachedTurn.audioChunks) {
          if (abortSignal?.aborted) break;
          emit({
            type: "audio_chunk",
            turnId,
            ...chunk,
          });
        }
      }

      if (abortSignal?.aborted) {
        emit({ type: "turn_aborted", turnId });
        return null;
      }

      const report = tracker.summarize({
        meetingId: session.meetingId,
        kbSource: cachedTurn.kbSource,
        kbChunksUsed: cachedTurn.kbChunks.length,
        grounded: cachedTurn.grounded,
        modelId: this.config.bedrockModelId,
        inputTokens: 0,
        outputTokens: 0,
        skippedLlm: true,
        cacheHit: "query",
      });

      this.store.addQaTurn(session.meetingId, {
        turnId,
        speaker,
        role: resolvedRole,
        attributedSpeaker,
        question: cleanedText,
        answer: cachedTurn.answer,
        grounded: cachedTurn.grounded,
        kbChunksCount: cachedTurn.kbChunks.length,
        cacheHit: "query",
        timestampIso: new Date().toISOString(),
      });
      this.store.addLatencyReport(session.meetingId, report);
      console.log("[LATENCY][CACHE_HIT]", JSON.stringify(report));

      emit({
        type: "assistant_done",
        turnId,
        aiSpeaker,
        attributedSpeaker: attributedAiSpeaker,
        text: cachedTurn.answer,
        grounded: cachedTurn.grounded,
        kbChunks: cachedTurn.kbChunks,
        cacheHit: "query",
        usage: { inputTokens: 0, outputTokens: 0, skippedLlm: true },
      });
      emit({ type: "latency_report", report });
      if (cachedTurn.audioChunks.length === 0) {
        emit({ type: "assistant_state", state: "listening", turnId });
      }
      return { turnId, answer: cachedTurn.answer, report };
    }

    const kbResult = await this.retriever.retrieve(query, {
      ownerName: resolvedOwner,
      topK: 4,
    });
    tracker.mark("T2_kb_done");

    const kbChunkSummaries = kbResult.chunks.map((c) => ({
      id: c.id,
      title: c.title,
      score: c.score,
      preview: c.text.slice(0, 140),
    }));

    emit({
      type: "kb_context",
      turnId,
      source: kbResult.source,
      chunks: kbChunkSummaries,
    });

    const splitter = new SentenceStreamSplitter({ minSentenceChars: 24 });
    const fullReplyParts = [];
    const producedAudioChunks = [];
    let sentenceIndex = 0;
    let firstAudioSent = false;
    let ttsErrorOccurred = false;
    let phraseCacheHitCount = 0;
    let usage = { inputTokens: 0, outputTokens: 0, skippedLlm: false };
    let ttsQueue = Promise.resolve();

    const enqueueSentence = (sentenceText) => {
      const cleanSentence = (sentenceText || "").trim();
      if (!cleanSentence || abortSignal?.aborted) return;

      const idx = sentenceIndex;
      sentenceIndex += 1;

      if (idx === 0) {
        tracker.mark("T4_first_sentence");
      }

      const safeSentence = containsForbiddenCommitment(cleanSentence)
        ? COMMITMENT_REFUSAL
        : cleanSentence;

      ttsQueue = ttsQueue.then(async () => {
        if (abortSignal?.aborted) return;

        try {
          const speechText = normalizeForSpeech(safeSentence);
          if (!speechText) return;
          const languageCode = this.polly.resolveLanguageCode(speechText, language);

          let mp3Buffer = this.cache?.getPhraseAudio({
            voiceId: this.polly.voiceId,
            languageCode,
            speechText,
          });

          if (mp3Buffer) {
            phraseCacheHitCount += 1;
            if (idx === 0) {
              tracker.mark("T5_tts_first_byte");
              tracker.mark("T6_tts_sentence_done");
            }
          } else {
            const synthResult = await this.polly.synthesizeSentenceMp3(safeSentence, {
              languageHint: language,
              abortSignal,
              onFirstByte: () => {
                if (idx === 0) {
                  tracker.mark("T5_tts_first_byte");
                }
              },
            });
            if (abortSignal?.aborted) return;
            mp3Buffer = synthResult.mp3Buffer;
            if (idx === 0) {
              tracker.mark("T6_tts_sentence_done");
            }
            if (mp3Buffer.length > 0) {
              this.cache?.setPhraseAudio({
                voiceId: this.polly.voiceId,
                languageCode: synthResult.languageCode,
                speechText: synthResult.speechText,
                mp3Buffer,
              });
            }
          }

          if (abortSignal?.aborted) return;

          if (mp3Buffer && mp3Buffer.length > 0) {
            const chunkPayload = {
              sentenceIndex: idx,
              text: safeSentence,
              spokenText: speechText,
              languageCode,
              mimeType: "audio/mpeg",
              audioBase64: mp3Buffer.toString("base64"),
            };
            producedAudioChunks.push(chunkPayload);

            if (!firstAudioSent) {
              firstAudioSent = true;
              tracker.mark("T7_audio_tx_start");
              emit({ type: "assistant_state", state: "speaking", turnId });
            }
            emit({
              type: "audio_chunk",
              turnId,
              ...chunkPayload,
            });
          }
        } catch (err) {
          if (abortSignal?.aborted || err?.name === "AbortError") return;
          ttsErrorOccurred = true;
          console.error(`[polly] synthesis failed for turn=${turnId}:`, err.message);
          emit({
            type: "assistant_text_fallback",
            turnId,
            sentenceIndex: idx,
            text: safeSentence,
            error: err.message,
          });
        }
      });
    };

    try {
      for await (const event of this.responder.streamGroundedAnswer({
        question: query,
        speaker: attributedSpeaker,
        ownerName: resolvedOwner,
        companyName: this.config.companyName,
        chunks: kbResult.chunks,
        recentUtterances: session.utterances.slice(0, -1),
        abortSignal,
      })) {
        if (abortSignal?.aborted) break;

        if (event.type === "token") {
          if (fullReplyParts.length === 0) {
            tracker.mark("T3_llm_first_token");
          }
          fullReplyParts.push(event.text);
          emit({
            type: "assistant_token",
            turnId,
            aiSpeaker,
            attributedSpeaker: attributedAiSpeaker,
            token: event.text,
          });

          const readySentences = splitter.push(event.text);
          for (const sentence of readySentences) {
            enqueueSentence(sentence);
          }
        } else if (event.type === "usage") {
          usage = event;
        }
      }

      if (!abortSignal?.aborted) {
        for (const tail of splitter.flush()) {
          enqueueSentence(tail);
        }
      }
      await ttsQueue;
    } catch (err) {
      if (!abortSignal?.aborted && err?.name !== "AbortError") {
        console.error(`[pipeline] LLM/orchestration error turn=${turnId}:`, err);
        emit({
          type: "error",
          turnId,
          message: `Bedrock error: ${err.message}`,
        });
      }
    }

    if (abortSignal?.aborted) {
      emit({
        type: "turn_aborted",
        turnId,
      });
      return null;
    }

    let finalReply = fullReplyParts.join("").trim();
    if (containsForbiddenCommitment(finalReply)) {
      finalReply = COMMITMENT_REFUSAL;
    }

    const cacheHitType = phraseCacheHitCount > 0 ? "phrase" : null;
    if (finalReply && !ttsErrorOccurred) {
      this.cache?.setQueryResult({
        kbVersion,
        language,
        query,
        result: {
          answer: finalReply,
          grounded: kbResult.chunks.length > 0,
          kbSource: kbResult.source,
          kbChunks: kbChunkSummaries,
          audioChunks: producedAudioChunks,
        },
      });
    }

    const report = tracker.summarize({
      meetingId: session.meetingId,
      kbSource: kbResult.source,
      kbChunksUsed: kbResult.chunks.length,
      grounded: kbResult.chunks.length > 0,
      modelId: this.config.bedrockModelId,
      inputTokens: usage.inputTokens,
      outputTokens: usage.outputTokens,
      skippedLlm: Boolean(usage.skippedLlm),
      cacheHit: cacheHitType,
      ttsFallback: ttsErrorOccurred,
    });

    this.store.addQaTurn(session.meetingId, {
      turnId,
      speaker,
      role: resolvedRole,
      attributedSpeaker,
      question: cleanedText,
      answer: finalReply,
      grounded: kbResult.chunks.length > 0,
      kbChunksCount: kbResult.chunks.length,
      cacheHit: cacheHitType,
      timestampIso: new Date().toISOString(),
    });
    this.store.addLatencyReport(session.meetingId, report);

    console.log("[LATENCY]", JSON.stringify(report));

    emit({
      type: "assistant_done",
      turnId,
      aiSpeaker,
      attributedSpeaker: attributedAiSpeaker,
      text: finalReply,
      grounded: kbResult.chunks.length > 0,
      kbChunks: kbChunkSummaries,
      cacheHit: cacheHitType,
      usage,
    });
    emit({
      type: "latency_report",
      report,
    });
    if (producedAudioChunks.length === 0) {
      emit({ type: "assistant_state", state: "listening", turnId });
    }

    return { turnId, answer: finalReply, report };
  }
}
