import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  RoomManager,
  formatAttributedSpeaker,
  normalizeRole,
} from "../src/rooms/roomManager.js";
import { LocalJsonKbRetriever } from "../src/kb/retriever.js";
import { InMemoryMeetingStore } from "../src/session/memoryStore.js";
import { TurnOrchestrator } from "../src/pipeline/turnOrchestrator.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const KB_DIR = path.resolve(__dirname, "..", "kb");

function createFakeWs() {
  const sent = [];
  return {
    readyState: 1,
    sent,
    send(payload) {
      sent.push(JSON.parse(payload));
    },
    close() {
      this.readyState = 3;
    },
  };
}

test("normalizeRole and formatAttributedSpeaker attribute Host, Guest, and AI", () => {
  assert.equal(normalizeRole("host"), "host");
  assert.equal(normalizeRole("guest"), "attendee");
  assert.equal(formatAttributedSpeaker("Diksha", "host"), "[Host] Diksha");
  assert.equal(formatAttributedSpeaker("Rohan", "attendee"), "[Guest] Rohan");
  assert.equal(formatAttributedSpeaker("Diksha AI", "ai"), "[AI] Diksha AI");
});

test("RoomManager manages multi-participant rooms and broadcasts room_state + FLUSH_AUDIO", () => {
  const manager = new RoomManager({ defaultOwnerName: "Diksha" });
  const hostWs = createFakeWs();
  const guestWs = createFakeWs();

  const { room, participant: host } = manager.addParticipant("room-1", {
    name: "Diksha",
    role: "host",
    ws: hostWs,
  });
  const { participant: guest } = manager.addParticipant("room-1", {
    name: "Rohan",
    role: "attendee",
    ws: guestWs,
  });

  const snap = manager.snapshotRoomState(room);
  assert.equal(snap.participantCount, 2);
  assert.equal(snap.ownerName, "Diksha");
  assert.equal(snap.aiName, "Diksha AI");
  assert.deepEqual(
    snap.participants.map((p) => `${p.roleLabel}:${p.name}`),
    ["Host:Diksha", "Guest:Rohan"]
  );

  host.playbackActive = true;
  guest.playbackActive = true;
  const flushedAt = manager.abortActiveTurn(room, "barge_in");
  assert.ok(flushedAt);
  assert.equal(host.playbackActive, false);
  assert.equal(guest.playbackActive, false);
  assert.equal(hostWs.sent[0].type, "FLUSH_AUDIO");
  assert.equal(guestWs.sent[0].type, "FLUSH_AUDIO");

  manager.removeParticipant("room-1", guest.id);
  assert.equal(manager.snapshotRoomState(room).participantCount, 1);
});

test("TurnOrchestrator records attributed utterances and respects aiMuted", async () => {
  const retriever = new LocalJsonKbRetriever({ kbDir: KB_DIR, minScore: 0.2 });
  const store = new InMemoryMeetingStore();
  let llmCalls = 0;

  const orchestrator = new TurnOrchestrator({
    config: { ownerName: "Diksha", companyName: "Anmolix", bedrockModelId: "test", requireWakeWord: false },
    retriever,
    responder: {
      async *streamGroundedAnswer() {
        llmCalls += 1;
        yield { type: "token", text: "Test reply." };
      },
    },
    polly: {
      voiceId: "Kajal",
      resolveLanguageCode: () => "en-IN",
      async synthesizeSentenceMp3() {
        return { mp3Buffer: Buffer.from("MP3"), speechText: "Test reply.", languageCode: "en-IN" };
      },
    },
    store,
  });

  const events = [];
  await orchestrator.processTurn({
    meetingId: "room-2",
    speaker: "Rohan",
    speakerRole: "attendee",
    ownerName: "Diksha",
    text: "What does Anmolix build?",
    aiMuted: true,
    emit: (e) => events.push(e),
  });

  assert.equal(llmCalls, 0);
  const session = store.getSession("room-2");
  assert.equal(session.utterances.length, 1);
  assert.equal(session.utterances[0].attributedSpeaker, "[Guest] Rohan");
  assert.ok(events.some((e) => e.type === "assistant_state" && e.state === "muted"));
});
