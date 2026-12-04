import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { InMemoryResponseCache, normalizeCacheQuery } from "../src/cache/responseCache.js";
import { LocalJsonKbRetriever } from "../src/kb/retriever.js";
import { formatNotesMarkdown, parseNotesJson } from "../src/llm/bedrockNotes.js";
import { InMemoryMeetingStore } from "../src/session/memoryStore.js";
import { TurnOrchestrator, isIgnoredFillerFragment } from "../src/pipeline/turnOrchestrator.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const KB_DIR = path.resolve(__dirname, "..", "kb");

test("normalizeCacheQuery strips punctuation and extra spaces", () => {
  assert.equal(
    normalizeCacheQuery("  What is Anmolix's tech stack?! "),
    "what is anmolix s tech stack"
  );
});

test("InMemoryResponseCache invalidates by kbVersion and stores phrase buffers", () => {
  const cache = new InMemoryResponseCache();
  cache.setQueryResult({
    kbVersion: "v1",
    language: "en",
    query: "What does Anmolix build?",
    result: { answer: "An in-house AI meeting assistant.", grounded: true, kbSource: "local-kb", kbChunks: [], audioChunks: [] },
  });

  assert.ok(cache.getQueryResult({ kbVersion: "v1", language: "en", query: "what does anmolix build" }));
  assert.equal(cache.getQueryResult({ kbVersion: "v2", language: "en", query: "what does anmolix build" }), null);

  cache.setPhraseAudio({
    voiceId: "Kajal",
    languageCode: "en-IN",
    speechText: "Hello world",
    mp3Buffer: Buffer.from("MP3"),
  });
  assert.equal(
    cache.getPhraseAudio({ voiceId: "Kajal", languageCode: "en-IN", speechText: "Hello world" }).toString(),
    "MP3"
  );
});

test("TurnOrchestrator serves repeat queries from cache with zero LLM/Polly calls", async () => {
  const retriever = new LocalJsonKbRetriever({ kbDir: KB_DIR, minScore: 0.2 });
  const cache = new InMemoryResponseCache();
  const store = new InMemoryMeetingStore();

  let llmCalls = 0;
  let pollyCalls = 0;

  const responder = {
    async *streamGroundedAnswer() {
      llmCalls += 1;
      yield { type: "token", text: "Anmolix builds an in-house AI meeting assistant." };
      yield { type: "usage", inputTokens: 10, outputTokens: 8, skippedLlm: false };
    },
  };
  const polly = {
    voiceId: "Kajal",
    resolveLanguageCode: () => "en-IN",
    async synthesizeSentenceMp3() {
      pollyCalls += 1;
      return {
        mp3Buffer: Buffer.from("FAKE-MP3"),
        speechText: "Anmolix builds an in-house A I meeting assistant.",
        languageCode: "en-IN",
      };
    },
  };

  const orchestrator = new TurnOrchestrator({
    config: { ownerName: "Diksha", companyName: "Anmolix", bedrockModelId: "test-model", requireWakeWord: false },
    retriever,
    responder,
    polly,
    store,
    cache,
  });

  const events1 = [];
  await orchestrator.processTurn({
    meetingId: "m1",
    speaker: "Diksha",
    text: "What does Anmolix build?",
    emit: (e) => events1.push(e),
  });
  assert.equal(llmCalls, 1);
  assert.equal(pollyCalls, 1);

  const events2 = [];
  const res2 = await orchestrator.processTurn({
    meetingId: "m1",
    speaker: "Diksha",
    text: "what does anmolix build",
    emit: (e) => events2.push(e),
  });
  assert.equal(llmCalls, 1);
  assert.equal(pollyCalls, 1);
  assert.equal(res2.report.cacheHit, "query");
  assert.ok(events2.some((e) => e.type === "audio_chunk"));
});

test("isIgnoredFillerFragment drops short speaker echo fillers but keeps real questions", () => {
  assert.equal(isIgnoredFillerFragment("Thank you."), true);
  assert.equal(isIgnoredFillerFragment("We are."), true);
  assert.equal(isIgnoredFillerFragment("Why?"), false);
  assert.equal(isIgnoredFillerFragment("Diksha AI, thanks"), false);
});

test("parseNotesJson and formatNotesMarkdown produce structured Markdown notes", () => {
  const notes = parseNotesJson({
    meetingId: "anmolix-poc-1",
    modelId: "meta.llama3-70b-instruct-v1:0",
    rawText: JSON.stringify({
      summary: "Verified local audio loop and caching.",
      key_decisions: ["Use Kajal neural voice in ap-south-1"],
      action_items: ["Diksha: Demo Step 2 to manager"],
      open_questions: [],
    }),
  });
  assert.equal(notes.keyDecisions.length, 1);
  const md = formatNotesMarkdown(notes);
  assert.match(md, /## Key Decisions/);
  assert.match(md, /Diksha: Demo Step 2 to manager/);
});
