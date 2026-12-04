import crypto from "node:crypto";

/**
 * Step 1 in-memory meeting state store (no DynamoDB or S3 calls yet).
 */
export class InMemoryMeetingStore {
  constructor() {
    this.sessions = new Map();
  }

  createSession({ meetingId, ownerName, role = "host", title = "Anmolix Room" }) {
    const id = meetingId || `mtg-${crypto.randomBytes(4).toString("hex")}`;
    const session = {
      meetingId: id,
      title,
      ownerName,
      role,
      createdAt: new Date().toISOString(),
      utterances: [],
      qaTurns: [],
      latencyLogs: [],
      notes: null,
    };
    this.sessions.set(id, session);
    return session;
  }

  getOrCreateSession(meetingId, defaults = {}) {
    if (meetingId && this.sessions.has(meetingId)) {
      return this.sessions.get(meetingId);
    }
    return this.createSession({ meetingId, ...defaults });
  }

  getSession(meetingId) {
    return this.sessions.get(meetingId) || null;
  }

  addUtterance(meetingId, utterance) {
    const session = this.sessions.get(meetingId);
    if (!session) return;
    session.utterances.push({
      id: `utt-${session.utterances.length + 1}`,
      speaker: utterance.speaker || "Speaker",
      role: utterance.role || "attendee",
      attributedSpeaker: utterance.attributedSpeaker || utterance.speaker || "Speaker",
      text: utterance.text,
      language: utterance.language || "en",
      timestampIso: new Date().toISOString(),
    });
  }

  addQaTurn(meetingId, turn) {
    const session = this.sessions.get(meetingId);
    if (!session) return;
    session.qaTurns.push(turn);
  }

  addLatencyReport(meetingId, report) {
    const session = this.sessions.get(meetingId);
    if (!session) return;
    session.latencyLogs.push(report);
  }

  setNotes(meetingId, notes) {
    const session = this.sessions.get(meetingId);
    if (!session) return;
    session.notes = notes;
  }
}
