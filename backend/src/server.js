import http from "node:http";
import { performance } from "node:perf_hooks";
import express from "express";
import cors from "cors";
import WebSocket, { WebSocketServer } from "ws";

import { loadConfig } from "./config.js";
import { createKbRetriever } from "./kb/retriever.js";
import {
  BedrockConverseResponder,
  COMMITMENT_REFUSAL,
  NOT_FOUND_ANSWER,
} from "./llm/bedrockConverse.js";
import { BedrockNotesGenerator } from "./llm/bedrockNotes.js";
import { PollyTtsClient } from "./tts/pollyTts.js";
import { normalizeForSpeech } from "./tts/textNormalizer.js";
import { InMemoryResponseCache } from "./cache/responseCache.js";
import { InMemoryMeetingStore } from "./session/memoryStore.js";
import { TurnOrchestrator } from "./pipeline/turnOrchestrator.js";
import {
  RoomManager,
  formatAttributedSpeaker,
  normalizeRole,
} from "./rooms/roomManager.js";

const config = loadConfig();
const retriever = createKbRetriever(config);
const responder = new BedrockConverseResponder(config);
const notesGenerator = new BedrockNotesGenerator(config);
const polly = new PollyTtsClient(config.polly);
const responseCache = new InMemoryResponseCache();
const store = new InMemoryMeetingStore();
const roomManager = new RoomManager({
  defaultOwnerName: config.ownerName,
  defaultRequireWakeWord: config.requireWakeWord,
});
const orchestrator = new TurnOrchestrator({
  config,
  retriever,
  responder,
  polly,
  store,
  cache: responseCache,
});

async function prewarmCommonPhrases() {
  if (
    process.env.NODE_ENV === "test" ||
    config.useFakeBedrock ||
    !config.polly.accessKeyId ||
    !config.polly.secretAccessKey
  ) {
    return;
  }
  const phrases = [NOT_FOUND_ANSWER, COMMITMENT_REFUSAL];
  for (const phrase of phrases) {
    try {
      const { mp3Buffer, speechText, languageCode } = await polly.synthesizeSentenceMp3(
        phrase,
        { languageHint: "en" }
      );
      if (mp3Buffer.length > 0) {
        responseCache.setPhraseAudio({
          voiceId: polly.voiceId,
          languageCode,
          speechText: speechText || normalizeForSpeech(phrase),
          mp3Buffer,
        });
      }
    } catch (err) {
      console.warn("[cache] Phrase prewarm skipped:", err.message);
    }
  }
  console.log("[cache] Prewarmed common phrases:", responseCache.stats());
}

const app = express();
app.use(cors());
app.use(express.json());

app.get("/health", (_req, res) => {
  res.json({
    status: "ok",
    region: config.awsRegion,
    bedrockModelId: config.bedrockModelId,
    bedrockBearerConfigured: Boolean(config.bedrockBearerToken),
    kbSource: retriever.sourceName,
    kbVersion: retriever.kbVersion,
    pollyVoice: `${config.polly.voiceId} (${config.polly.engine})`,
    sttWorkerWsUrl: config.sttWorkerWsUrl,
    activeRooms: roomManager.rooms.size,
    cache: responseCache.stats(),
  });
});

app.get("/api/kb", (_req, res) => {
  if (typeof retriever.listDocumentsSummary === "function") {
    res.json({
      source: retriever.sourceName,
      kbVersion: retriever.kbVersion,
      documents: retriever.listDocumentsSummary(),
    });
    return;
  }
  res.json({
    source: retriever.sourceName,
    kbVersion: retriever.kbVersion,
    knowledgeBaseId: config.bedrockKbId,
  });
});

app.get("/api/cache/stats", (_req, res) => {
  res.json(responseCache.stats());
});

app.post("/api/meetings", (req, res) => {
  const { meetingId, ownerName, role, title } = req.body || {};
  const session = store.createSession({
    meetingId,
    ownerName: ownerName || config.ownerName,
    role: normalizeRole(role || "host"),
    title: title || "Anmolix Room",
  });
  res.status(201).json(session);
});

app.get("/api/meetings/:meetingId", (req, res) => {
  const session = store.getSession(req.params.meetingId);
  const room = roomManager.getRoom(req.params.meetingId);
  if (!session && !room) {
    res.status(404).json({ error: "Meeting not found" });
    return;
  }
  res.json({
    ...(session || { meetingId: req.params.meetingId, utterances: [], qaTurns: [], notes: null }),
    room: room ? roomManager.snapshotRoomState(room) : null,
  });
});

app.post("/api/meetings/:meetingId/notes", async (req, res) => {
  const { meetingId } = req.params;
  const requesterRole = normalizeRole(
    req.body?.role || req.headers["x-anmolix-role"] || "host"
  );
  if (requesterRole !== "host") {
    res.status(403).json({ error: "Only the meeting Host can end the meeting and generate notes." });
    return;
  }

  const room = roomManager.getRoom(meetingId);
  const session = store.getOrCreateSession(meetingId, {
    ownerName: room?.ownerName || req.body?.ownerName || config.ownerName,
    role: "host",
  });

  const utterances =
    session.utterances.length > 0
      ? session.utterances
      : Array.isArray(req.body?.utterances)
        ? req.body.utterances
        : [];
  const qaTurns =
    session.qaTurns.length > 0
      ? session.qaTurns
      : Array.isArray(req.body?.qaTurns)
        ? req.body.qaTurns
        : [];

  if (room) {
    roomManager.abortActiveTurn(room, "meeting_ended");
  }

  try {
    const started = performance.now();
    const { notes, markdown } = await notesGenerator.generate({
      meetingId: session.meetingId,
      utterances,
      qaTurns,
      ownerName: room?.ownerName || session.ownerName,
    });
    const generationMs = Number((performance.now() - started).toFixed(2));
    store.setNotes(session.meetingId, notes);

    if (room) {
      roomManager.broadcastJson(room, {
        type: "meeting_notes_ready",
        notes,
        markdown,
        generationMs,
      });
    }

    res.json({ notes, markdown, generationMs });
  } catch (err) {
    console.error(`[notes] Failed to generate notes for ${meetingId}:`, err);
    res.status(500).json({ error: `Notes generation failed: ${err.message}` });
  }
});

const server = http.createServer(app);
const wss = new WebSocketServer({ server, path: "/ws/meeting" });

function sendJson(ws, payload) {
  if (ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(payload));
  }
}

wss.on("connection", (clientWs, req) => {
  const url = new URL(req.url || "/ws/meeting", `http://${req.headers.host || "localhost"}`);
  const meetingId = (url.searchParams.get("meetingId") || "anmolix-room").trim();
  const speaker = (url.searchParams.get("speaker") || "Participant").trim();
  const role = normalizeRole(url.searchParams.get("role") || "host");

  const { room, participant } = roomManager.addParticipant(meetingId, {
    name: speaker,
    role,
    ws: clientWs,
  });

  const session = store.getOrCreateSession(room.meetingId, {
    ownerName: room.ownerName,
    role: "host",
  });
  session.ownerName = room.ownerName;

  const broadcastRoomState = () => {
    roomManager.broadcastJson(room, roomManager.snapshotRoomState(room));
  };

  sendJson(clientWs, {
    type: "session_ready",
    participantId: participant.id,
    meetingId: room.meetingId,
    ownerName: room.ownerName,
    aiName: `${room.ownerName} AI`,
    role: participant.role,
    roleLabel: participant.roleLabel,
    kbSource: retriever.sourceName,
    kbVersion: retriever.kbVersion,
    requireWakeWord: room.requireWakeWord,
    aiMuted: room.aiMuted,
    sttConnected: false,
    existingUtterances: session.utterances.slice(-40),
    existingQaTurns: session.qaTurns.slice(-20),
  });
  broadcastRoomState();

  const runRoomTurn = async (sourceParticipant, { text, language, t0, t1, sttMs }) => {
    roomManager.abortActiveTurn(room, "new_turn");
    const controller = new AbortController();
    room.activeTurnAbort = controller;

    try {
      await orchestrator.processTurn({
        meetingId: room.meetingId,
        speaker: sourceParticipant.name,
        speakerRole: sourceParticipant.role,
        ownerName: room.ownerName,
        text,
        language,
        t0SpeechEndEpochMs: t0,
        t1SttDoneEpochMs: t1,
        sttMs,
        requireWakeWord: room.requireWakeWord,
        aiMuted: room.aiMuted,
        emit: (msg) => {
          if (msg.type === "assistant_state") {
            room.assistantState = msg.state;
          }
          if (msg.type === "audio_chunk") {
            room.lastAudioTxEpochMs = Date.now();
            for (const p of room.participants.values()) {
              p.playbackActive = true;
            }
            roomManager.setRoomEchoGuard(room, true);
          }
          roomManager.broadcastJson(room, msg);
        },
        abortSignal: controller.signal,
      });
    } finally {
      if (room.activeTurnAbort === controller) {
        room.activeTurnAbort = null;
      }
    }
  };

  const connectParticipantStt = () => {
    let sttWs;
    try {
      sttWs = new WebSocket(config.sttWorkerWsUrl);
    } catch (err) {
      participant.sttConnected = false;
      console.error("[stt-bridge] Invalid STT worker URL:", config.sttWorkerWsUrl, err.message);
      sendJson(clientWs, {
        type: "error",
        message: `Invalid STT_WORKER_WS_URL (${config.sttWorkerWsUrl}): ${err.message}. Voice transcription is unavailable; text chat still works.`,
      });
      return;
    }
    participant.sttWs = sttWs;

    sttWs.on("open", () => {
      participant.sttConnected = true;
      if (room.activeTurnAbort || roomManager.anyPlaybackActive(room)) {
        sttWs.send(JSON.stringify({ type: "echo_guard", active: true }));
      }
      sendJson(clientWs, {
        type: "stt_status",
        sttConnected: true,
      });
    });

    sttWs.on("message", (rawData) => {
      let msg;
      try {
        msg = JSON.parse(rawData.toString("utf8"));
      } catch {
        return;
      }

      if (msg.type === "speech_start") {
        participant.speaking = true;

        // Real-time barge-in: any participant speaking firmly interrupts active AI turn
        const msSinceAudioStart = Date.now() - (room.lastAudioTxEpochMs || 0);
        const inSpeakerOnsetGrace = room.lastAudioTxEpochMs && msSinceAudioStart < 600;
        if (!inSpeakerOnsetGrace && (room.activeTurnAbort !== null || roomManager.anyPlaybackActive(room))) {
          const bargeStart = performance.now();
          const flushEpochMs = roomManager.abortActiveTurn(room, "barge_in");
          const backendStopMs = Number((performance.now() - bargeStart).toFixed(2));
          room.lastBargeInBackendStopMs = backendStopMs;
          console.log(
            `[BARGE_IN][${room.meetingId}] ${participant.name} (${participant.roleLabel}) aborted AI turn in ${backendStopMs} ms`
          );
          roomManager.broadcastJson(room, {
            type: "barge_in_triggered",
            byParticipantId: participant.id,
            bySpeaker: participant.name,
            tsEpochMs: flushEpochMs || Date.now(),
            backendStopMs,
          });
        }

        if (!room.aiMuted) {
          room.assistantState = "hearing";
          roomManager.broadcastJson(room, { type: "assistant_state", state: "hearing" });
        }
        roomManager.broadcastJson(room, {
          type: "vad_speech_start",
          participantId: participant.id,
          tsEpochMs: msg.ts_epoch_ms,
        });
        broadcastRoomState();
      } else if (msg.type === "speech_end") {
        participant.speaking = false;
        roomManager.broadcastJson(room, {
          type: "vad_speech_end",
          participantId: participant.id,
          t0SpeechEndEpochMs: msg.t0_speech_end_epoch_ms,
        });
        broadcastRoomState();
      } else if (msg.type === "transcript_final") {
        participant.speaking = false;
        const transcriptText = (msg.text || "").trim();
        const attributedSpeaker = formatAttributedSpeaker(participant.name, participant.role);

        if (transcriptText) {
          roomManager.broadcastJson(room, {
            type: "transcript_final",
            participantId: participant.id,
            speaker: participant.name,
            role: participant.role,
            roleLabel: participant.roleLabel,
            attributedSpeaker,
            text: transcriptText,
            language: msg.language,
            audioDurationMs: msg.audio_duration_ms,
            sttMs: msg.stt_ms,
            timestampIso: new Date().toISOString(),
          });
          void runRoomTurn(participant, {
            text: transcriptText,
            language: msg.language || "en",
            t0: msg.t0_speech_end_epoch_ms,
            t1: msg.t1_stt_done_epoch_ms,
            sttMs: msg.stt_ms,
          });
        } else {
          room.assistantState = room.aiMuted ? "muted" : "listening";
          roomManager.broadcastJson(room, {
            type: "assistant_state",
            state: room.assistantState,
          });
        }
        broadcastRoomState();
      }
    });

    sttWs.on("error", (err) => {
      participant.sttConnected = false;
      console.error("[stt-bridge] WebSocket error:", err.message);
      sendJson(clientWs, {
        type: "error",
        message: `STT worker unreachable at ${config.sttWorkerWsUrl} (${err.message}). Voice transcription is unavailable; text chat still works.`,
      });
    });

    sttWs.on("close", () => {
      participant.sttConnected = false;
    });
  };

  connectParticipantStt();

  clientWs.on("message", (data, isBinary) => {
    if (isBinary) {
      if (
        !participant.muted &&
        participant.sttConnected &&
        participant.sttWs?.readyState === WebSocket.OPEN
      ) {
        participant.sttWs.send(data, { binary: true });
      }
      return;
    }

    let cmd;
    try {
      cmd = JSON.parse(data.toString("utf8"));
    } catch {
      return;
    }

    if (cmd.type === "config") {
      // Language hint is per-participant STT stream
      if (
        cmd.language &&
        participant.sttConnected &&
        participant.sttWs?.readyState === WebSocket.OPEN
      ) {
        participant.sttWs.send(JSON.stringify({ type: "config", language: cmd.language }));
      }

      const wantsRoomChange =
        typeof cmd.requireWakeWord === "boolean" || typeof cmd.aiMuted === "boolean";
      if (wantsRoomChange) {
        if (participant.role !== "host") {
          sendJson(clientWs, {
            type: "permission_denied",
            action: "config",
            message: "Only the Host can change room-wide AI controls.",
          });
          return;
        }
        if (typeof cmd.requireWakeWord === "boolean") {
          room.requireWakeWord = cmd.requireWakeWord;
        }
        if (typeof cmd.aiMuted === "boolean") {
          room.aiMuted = cmd.aiMuted;
          if (room.aiMuted) {
            roomManager.abortActiveTurn(room, "ai_muted_by_host");
            room.assistantState = "muted";
          } else {
            room.assistantState = "listening";
          }
          roomManager.broadcastJson(room, {
            type: "assistant_state",
            state: room.assistantState,
          });
        }
        broadcastRoomState();
      }
    } else if (cmd.type === "mic_state") {
      participant.muted = Boolean(cmd.muted);
      if (participant.muted) {
        participant.speaking = false;
      }
      broadcastRoomState();
    } else if (cmd.type === "interrupt") {
      if (participant.role !== "host") {
        sendJson(clientWs, {
          type: "permission_denied",
          action: "interrupt",
          message: "Only the Host can manually interrupt the AI via controls (speak to barge in naturally).",
        });
        return;
      }
      const bargeStart = performance.now();
      roomManager.abortActiveTurn(room, "host_interrupt");
      room.lastBargeInBackendStopMs = Number((performance.now() - bargeStart).toFixed(2));
      room.assistantState = room.aiMuted ? "muted" : "listening";
      roomManager.broadcastJson(room, {
        type: "assistant_state",
        state: room.assistantState,
      });
    } else if (cmd.type === "barge_in_ack") {
      const clientFlushMs = Number(cmd.clientFlushMs ?? 0);
      const backendStopMs = room.lastBargeInBackendStopMs ?? 0;
      const totalStopMs = Number((backendStopMs + clientFlushMs).toFixed(2));
      console.log(
        `[BARGE_IN_ACK][${room.meetingId}] backend=${backendStopMs}ms client=${clientFlushMs}ms total=${totalStopMs}ms`
      );
      roomManager.broadcastJson(room, {
        type: "barge_in_report",
        backendStopMs,
        clientFlushMs,
        totalStopMs,
      });
    } else if (cmd.type === "playback_state") {
      participant.playbackActive = Boolean(cmd.playing);
      if (roomManager.anyPlaybackActive(room)) {
        roomManager.setRoomEchoGuard(room, true);
      } else {
        if (room.echoTailTimer) clearTimeout(room.echoTailTimer);
        room.echoTailTimer = setTimeout(() => {
          if (!roomManager.anyPlaybackActive(room)) {
            roomManager.setRoomEchoGuard(room, false);
          }
        }, 350);
      }
    } else if (cmd.type === "flush") {
      if (participant.sttConnected && participant.sttWs?.readyState === WebSocket.OPEN) {
        participant.sttWs.send(JSON.stringify({ type: "flush" }));
      }
    } else if (cmd.type === "text_question" && typeof cmd.text === "string") {
      const trimmed = cmd.text.trim();
      if (!trimmed) return;
      const now = Date.now();
      const attributedSpeaker = formatAttributedSpeaker(participant.name, participant.role);
      roomManager.broadcastJson(room, {
        type: "transcript_final",
        participantId: participant.id,
        speaker: participant.name,
        role: participant.role,
        roleLabel: participant.roleLabel,
        attributedSpeaker,
        text: trimmed,
        language: cmd.language || "en",
        sttMs: 0,
        timestampIso: new Date().toISOString(),
      });
      void runRoomTurn(participant, {
        text: trimmed,
        language: cmd.language || "en",
        t0: now,
        t1: now,
        sttMs: 0,
      });
    }
  });

  clientWs.on("close", () => {
    roomManager.removeParticipant(room.meetingId, participant.id);
    if (room.participants.size > 0) {
      if (!roomManager.anyPlaybackActive(room)) {
        roomManager.setRoomEchoGuard(room, false);
      }
      broadcastRoomState();
    }
  });
});

server.listen(config.port, "0.0.0.0", () => {
  console.log(
    `[backend] Listening on http://127.0.0.1:${config.port} | kb=${retriever.sourceName} (${retriever.kbVersion}) | model=${config.bedrockModelId} | region=${config.awsRegion}`
  );
  void prewarmCommonPhrases();
});
