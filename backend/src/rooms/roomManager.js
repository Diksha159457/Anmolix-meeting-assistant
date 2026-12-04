import crypto from "node:crypto";

export function normalizeRole(rawRole) {
  const r = String(rawRole || "").trim().toLowerCase();
  return r === "host" || r === "admin" ? "host" : "attendee";
}

export function roleDisplayLabel(role) {
  return normalizeRole(role) === "host" ? "Host" : "Guest";
}

export function formatAttributedSpeaker(name, role) {
  if (role === "ai") return `[AI] ${name}`;
  return `[${roleDisplayLabel(role)}] ${name}`;
}

/**
 * Coordinates multi-participant meeting rooms, Host vs. Guest permissions,
 * room-wide echo-guard, and room-wide event broadcasting.
 */
export class RoomManager {
  constructor({ defaultOwnerName = "Diksha", defaultRequireWakeWord = false } = {}) {
    this.defaultOwnerName = defaultOwnerName;
    this.defaultRequireWakeWord = defaultRequireWakeWord;
    this.rooms = new Map();
  }

  getOrCreateRoom(meetingId, { ownerName, requireWakeWord } = {}) {
    const id = (meetingId || "anmolix-room").trim();
    let room = this.rooms.get(id);
    if (!room) {
      room = {
        meetingId: id,
        ownerName: (ownerName || this.defaultOwnerName).trim(),
        createdAt: new Date().toISOString(),
        requireWakeWord: requireWakeWord ?? this.defaultRequireWakeWord,
        aiMuted: false,
        assistantState: "listening",
        participants: new Map(),
        activeTurnAbort: null,
        echoTailTimer: null,
        lastBargeInBackendStopMs: null,
      };
      this.rooms.set(id, room);
    }
    return room;
  }

  getRoom(meetingId) {
    return this.rooms.get(meetingId) || null;
  }

  addParticipant(meetingId, { name, role, ws }) {
    const normalizedRole = normalizeRole(role);
    const cleanName = (name || (normalizedRole === "host" ? "Host" : "Guest")).trim();
    const room = this.getOrCreateRoom(meetingId, {
      ownerName: normalizedRole === "host" ? cleanName : this.defaultOwnerName,
    });

    // If the first host joins an existing guest-created room, bind AI identity to Host
    if (normalizedRole === "host") {
      const hasOtherHost = Array.from(room.participants.values()).some(
        (p) => p.role === "host"
      );
      if (!hasOtherHost) {
        room.ownerName = cleanName;
      }
    }

    const participantId = `p-${crypto.randomBytes(4).toString("hex")}`;
    const participant = {
      id: participantId,
      name: cleanName,
      role: normalizedRole,
      roleLabel: roleDisplayLabel(normalizedRole),
      speaking: false,
      muted: false,
      playbackActive: false,
      joinedAt: new Date().toISOString(),
      ws,
      sttWs: null,
      sttConnected: false,
    };
    room.participants.set(participantId, participant);
    return { room, participant };
  }

  removeParticipant(meetingId, participantId) {
    const room = this.rooms.get(meetingId);
    if (!room) return null;
    const participant = room.participants.get(participantId);
    if (participant) {
      if (participant.sttWs && participant.sttWs.readyState === 1) {
        participant.sttWs.close();
      }
      room.participants.delete(participantId);
    }

    if (room.participants.size === 0) {
      if (room.echoTailTimer) {
        clearTimeout(room.echoTailTimer);
        room.echoTailTimer = null;
      }
      if (room.activeTurnAbort) {
        room.activeTurnAbort.abort();
        room.activeTurnAbort = null;
      }
    }
    return room;
  }

  snapshotRoomState(room) {
    return {
      type: "room_state",
      meetingId: room.meetingId,
      createdAt: room.createdAt,
      ownerName: room.ownerName,
      aiName: `${room.ownerName} AI`,
      requireWakeWord: room.requireWakeWord,
      aiMuted: room.aiMuted,
      assistantState: room.assistantState,
      participantCount: room.participants.size,
      participants: Array.from(room.participants.values()).map((p) => ({
        id: p.id,
        name: p.name,
        role: p.role,
        roleLabel: p.roleLabel,
        speaking: p.speaking,
        muted: p.muted,
        joinedAt: p.joinedAt,
      })),
    };
  }

  broadcastJson(room, payload, { excludeParticipantId = null } = {}) {
    const encoded = JSON.stringify(payload);
    for (const p of room.participants.values()) {
      if (excludeParticipantId && p.id === excludeParticipantId) continue;
      if (p.ws && p.ws.readyState === 1) {
        p.ws.send(encoded);
      }
    }
  }

  setRoomEchoGuard(room, active) {
    if (room.echoTailTimer) {
      clearTimeout(room.echoTailTimer);
      room.echoTailTimer = null;
    }
    const msg = JSON.stringify({ type: "echo_guard", active: Boolean(active) });
    for (const p of room.participants.values()) {
      if (p.sttConnected && p.sttWs && p.sttWs.readyState === 1) {
        p.sttWs.send(msg);
      }
    }
  }

  anyPlaybackActive(room) {
    for (const p of room.participants.values()) {
      if (p.playbackActive) return true;
    }
    return false;
  }

  abortActiveTurn(room, reason = "interrupted") {
    const hadActiveWork = Boolean(room.activeTurnAbort) || this.anyPlaybackActive(room);
    if (room.activeTurnAbort) {
      room.activeTurnAbort.abort();
      room.activeTurnAbort = null;
    }
    for (const p of room.participants.values()) {
      p.playbackActive = false;
    }
    this.setRoomEchoGuard(room, false);

    if (hadActiveWork) {
      const tsEpochMs = Date.now();
      room.assistantState = room.aiMuted ? "muted" : "listening";
      this.broadcastJson(room, { type: "FLUSH_AUDIO", reason, tsEpochMs });
      return tsEpochMs;
    }
    return null;
  }
}
