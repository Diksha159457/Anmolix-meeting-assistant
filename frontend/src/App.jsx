import { useEffect, useRef, useState } from "react";
import { StreamingAudioPlayer } from "./audio/audioPlayer";
import LobbyView from "./components/LobbyView";
import MeetingRoomView from "./components/MeetingRoomView";
import NotesModal from "./components/NotesModal";
import "./App.css";

function getInitialRoomId() {
  const params = new URLSearchParams(window.location.search);
  const fromUrl = params.get("room");
  return fromUrl && fromUrl.trim() ? fromUrl.trim() : "anmolix-sync-101";
}

function buildWsUrl({ meetingId, speaker, role }) {
  const backendBase = (import.meta.env.VITE_BACKEND_URL || "").replace(/\/$/, "");
  const wsBase = backendBase ? backendBase.replace(/^http/, "ws") : `${window.location.protocol === "https:" ? "wss:" : "ws:"}//${window.location.host}`;
  const params = new URLSearchParams({
    meetingId: meetingId.trim(),
    speaker: speaker.trim(),
    role,
  });
  return `${wsBase}/ws/meeting?${params.toString()}`;
}

export default function App() {
  const [meetingId, setMeetingId] = useState(getInitialRoomId);
  const [speaker, setSpeaker] = useState("Diksha");
  const [role, setRole] = useState("host");
  const [language, setLanguage] = useState("auto");

  const [inRoom, setInRoom] = useState(false);
  const [participantId, setParticipantId] = useState("");
  const [roomState, setRoomState] = useState(null);
  const [muted, setMuted] = useState(false);
  const [assistantState, setAssistantState] = useState("listening");
  const [errorBanner, setErrorBanner] = useState("");

  const [feed, setFeed] = useState([]);
  const [latestLatency, setLatestLatency] = useState(null);
  const [latestBargeIn, setLatestBargeIn] = useState(null);

  const [notesLoading, setNotesLoading] = useState(false);
  const [meetingNotes, setMeetingNotes] = useState(null);
  const [notesMarkdown, setNotesMarkdown] = useState("");
  const [showNotesView, setShowNotesView] = useState(false);
  const [copiedMd, setCopiedMd] = useState(false);

  const wsRef = useRef(null);
  const playerRef = useRef(null);
  const micStreamRef = useRef(null);
  const captureCtxRef = useRef(null);
  const workletNodeRef = useRef(null);
  const mutedRef = useRef(false);
  const feedRef = useRef([]);

  useEffect(() => {
    mutedRef.current = muted;
  }, [muted]);

  useEffect(() => {
    feedRef.current = feed;
  }, [feed]);

  useEffect(() => {
    playerRef.current = new StreamingAudioPlayer({
      onPlaybackChange: (playing) => {
        if (wsRef.current?.readyState === WebSocket.OPEN) {
          wsRef.current.send(JSON.stringify({ type: "playback_state", playing }));
        }
        if (playing) {
          setAssistantState("speaking");
        } else {
          setAssistantState((prev) => (prev === "speaking" ? "listening" : prev));
        }
      },
    });
    return () => {
      stopMic();
      wsRef.current?.close();
      playerRef.current?.close();
    };
  }, []);

  const appendFeed = (item) => {
    setFeed((prev) => [
      ...prev.slice(-100),
      { id: `${Date.now()}-${Math.random()}`, ts: Date.now(), ...item },
    ]);
  };

  const stopMic = () => {
    workletNodeRef.current?.disconnect();
    workletNodeRef.current = null;
    if (captureCtxRef.current) {
      void captureCtxRef.current.close();
      captureCtxRef.current = null;
    }
    if (micStreamRef.current) {
      micStreamRef.current.getTracks().forEach((t) => t.stop());
      micStreamRef.current = null;
    }
  };

  const startMic = async () => {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    micStreamRef.current = stream;

    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    const ctx = new AudioCtx({ sampleRate: 16000 });
    captureCtxRef.current = ctx;

    await ctx.audioWorklet.addModule("/pcm-processor.js");
    const source = ctx.createMediaStreamSource(stream);
    const worklet = new AudioWorkletNode(ctx, "pcm16-downsample-processor");

    worklet.port.onmessage = (event) => {
      if (mutedRef.current) return;
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(event.data);
      }
    };

    source.connect(worklet);
    workletNodeRef.current = worklet;
  };

  const handleJoin = async () => {
    setErrorBanner("");
    setMeetingNotes(null);
    setNotesMarkdown("");
    setShowNotesView(false);
    setFeed([]);
    setLatestLatency(null);
    setLatestBargeIn(null);
    setMuted(false);
    playerRef.current?.ensureContext();

    const ws = new WebSocket(buildWsUrl({ meetingId, speaker, role }));
    ws.binaryType = "arraybuffer";
    wsRef.current = ws;

    ws.onopen = async () => {
      setInRoom(true);
      ws.send(JSON.stringify({ type: "config", language }));
      try {
        await startMic();
      } catch (err) {
        setErrorBanner(`Microphone unavailable: ${err.message}`);
      }
    };

    ws.onmessage = (event) => {
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch {
        return;
      }

      if (msg.type === "session_ready") {
        setParticipantId(msg.participantId || "");
        if (Array.isArray(msg.existingUtterances) && msg.existingUtterances.length > 0) {
          const hydrated = msg.existingUtterances.map((u) => ({
            id: u.id,
            kind: "user",
            speaker: u.speaker,
            attributedSpeaker: u.attributedSpeaker || u.speaker,
            text: u.text,
            timestampIso: u.timestampIso,
            ts: Date.now(),
          }));
          setFeed(hydrated);
        }
      } else if (msg.type === "room_state") {
        setRoomState(msg);
      } else if (msg.type === "assistant_state") {
        if (!(msg.state === "listening" && playerRef.current?.isPlaying)) {
          setAssistantState(msg.state);
        }
      } else if (msg.type === "transcript_final") {
        if (msg.text) {
          appendFeed({
            kind: "user",
            speaker: msg.speaker,
            attributedSpeaker: msg.attributedSpeaker || msg.speaker,
            text: msg.text,
            timestampIso: msg.timestampIso || new Date().toISOString(),
          });
        }
      } else if (msg.type === "transcript_ignored") {
        setFeed((prev) =>
          prev.filter(
            (item) =>
              !(item.kind === "user" && item.text === msg.text && Date.now() - item.ts < 3000)
          )
        );
      } else if (msg.type === "assistant_token") {
        setFeed((prev) => {
          const existingIdx = prev.findIndex(
            (x) => x.kind === "assistant" && x.turnId === msg.turnId
          );
          if (existingIdx === -1) {
            return [
              ...prev,
              {
                id: msg.turnId,
                turnId: msg.turnId,
                kind: "assistant",
                speaker: msg.aiSpeaker || "Anmolix AI",
                attributedSpeaker: msg.attributedSpeaker || "[AI] Anmolix AI",
                text: msg.token,
                streaming: true,
                kbChunks: [],
                timestampIso: new Date().toISOString(),
              },
            ];
          }
          const next = [...prev];
          next[existingIdx] = {
            ...next[existingIdx],
            text: next[existingIdx].text + msg.token,
          };
          return next;
        });
      } else if (msg.type === "kb_context") {
        setFeed((prev) =>
          prev.map((x) =>
            x.turnId === msg.turnId ? { ...x, kbChunks: msg.chunks || [] } : x
          )
        );
      } else if (msg.type === "audio_chunk") {
        void playerRef.current?.enqueueBase64Mp3(msg.audioBase64);
      } else if (msg.type === "FLUSH_AUDIO" || msg.type === "audio_flush") {
        const flushStart = performance.now();
        playerRef.current?.flush();
        const clientFlushMs = Number((performance.now() - flushStart).toFixed(2));
        if (msg.reason === "barge_in" && ws.readyState === WebSocket.OPEN) {
          ws.send(
            JSON.stringify({
              type: "barge_in_ack",
              serverTsEpochMs: msg.tsEpochMs,
              clientStoppedEpochMs: Date.now(),
              clientFlushMs,
            })
          );
        }
        setFeed((prev) =>
          prev.map((x) =>
            x.kind === "assistant" && x.streaming
              ? { ...x, streaming: false, interrupted: true }
              : x
          )
        );
      } else if (msg.type === "barge_in_report") {
        setLatestBargeIn({
          backendStopMs: msg.backendStopMs,
          clientFlushMs: msg.clientFlushMs,
          totalStopMs: msg.totalStopMs,
          at: new Date().toLocaleTimeString(),
        });
      } else if (msg.type === "assistant_done") {
        setFeed((prev) =>
          prev.map((x) =>
            x.turnId === msg.turnId
              ? {
                  ...x,
                  attributedSpeaker: msg.attributedSpeaker || x.attributedSpeaker,
                  text: msg.text,
                  streaming: false,
                  grounded: msg.grounded,
                  cacheHit: msg.cacheHit || null,
                  kbChunks: msg.kbChunks || x.kbChunks || [],
                }
              : x
          )
        );
      } else if (msg.type === "meeting_notes_ready") {
        setMeetingNotes(msg.notes);
        setNotesMarkdown(msg.markdown || "");
        setShowNotesView(true);
      } else if (msg.type === "permission_denied") {
        setErrorBanner(msg.message);
        setTimeout(() => setErrorBanner(""), 3500);
      } else if (msg.type === "assistant_text_fallback") {
        setErrorBanner(`Polly fallback (text only): ${msg.error}`);
      } else if (msg.type === "latency_report") {
        setLatestLatency(msg.report);
      } else if (msg.type === "error") {
        setErrorBanner(msg.message);
      }
    };

    ws.onclose = () => {
      stopMic();
      setInRoom(false);
    };
  };

  const handleLeaveRoom = () => {
    stopMic();
    playerRef.current?.flush();
    wsRef.current?.close();
    wsRef.current = null;
    setInRoom(false);
  };

  const handleToggleMute = () => {
    const next = !muted;
    setMuted(next);
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "mic_state", muted: next }));
    }
  };

  const handleLanguageChange = (nextLang) => {
    setLanguage(nextLang);
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "config", language: nextLang }));
    }
  };

  const handleToggleWakeWord = (nextVal) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "config", requireWakeWord: nextVal }));
    }
  };

  const handleToggleAiMuted = (nextVal) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "config", aiMuted: nextVal }));
    }
  };

  const handleInterruptAi = () => {
    playerRef.current?.flush();
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "interrupt" }));
    }
  };

  const handleSendText = (text) => {
    if (!text || wsRef.current?.readyState !== WebSocket.OPEN) return;
    playerRef.current?.ensureContext();
    wsRef.current.send(
      JSON.stringify({
        type: "text_question",
        text,
        language: language === "hi" ? "hi" : "en",
      })
    );
  };

  const handleEndMeetingAndNotes = async () => {
    setErrorBanner("");
    setNotesLoading(true);
    try {
      const currentFeed = feedRef.current;
      const utterances = currentFeed
        .filter((item) => item.kind === "user")
        .map((item) => ({
          speaker: item.speaker,
          attributedSpeaker: item.attributedSpeaker || item.speaker,
          text: item.text,
        }));
      const qaTurns = currentFeed
        .filter((item) => item.kind === "assistant")
        .map((item) => ({ speaker: "Participant", question: "", answer: item.text }));

      const apiBase = (import.meta.env.VITE_BACKEND_URL || "").replace(/\/$/, "");
      const resp = await fetch(`${apiBase}/api/meetings/${encodeURIComponent(meetingId)}/notes`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "x-anmolix-role": role,
        },
        body: JSON.stringify({
          ownerName: roomState?.ownerName || speaker,
          role,
          utterances,
          qaTurns,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        throw new Error(data.error || `HTTP ${resp.status}`);
      }
      setMeetingNotes(data.notes);
      setNotesMarkdown(data.markdown || "");
      setShowNotesView(true);
      handleLeaveRoom();
    } catch (err) {
      setErrorBanner(`Notes generation failed: ${err.message}`);
    } finally {
      setNotesLoading(false);
    }
  };

  const handleCopyMarkdown = async () => {
    if (!notesMarkdown) return;
    await navigator.clipboard.writeText(notesMarkdown);
    setCopiedMd(true);
    setTimeout(() => setCopiedMd(false), 1800);
  };

  const handleDownloadMarkdown = () => {
    if (!notesMarkdown) return;
    const blob = new Blob([notesMarkdown], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `anmolix-notes-${meetingId}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  if (showNotesView && meetingNotes) {
    return (
      <NotesModal
        notes={meetingNotes}
        markdown={notesMarkdown}
        copiedMd={copiedMd}
        stillConnected={inRoom}
        onCopyMarkdown={handleCopyMarkdown}
        onDownloadMarkdown={handleDownloadMarkdown}
        onCloseToRoom={() => setShowNotesView(false)}
        onBackToLobby={() => {
          handleLeaveRoom();
          setShowNotesView(false);
          setMeetingNotes(null);
        }}
      />
    );
  }

  if (!inRoom) {
    return (
      <LobbyView
        meetingId={meetingId}
        setMeetingId={setMeetingId}
        speaker={speaker}
        setSpeaker={setSpeaker}
        role={role}
        setRole={setRole}
        language={language}
        setLanguage={setLanguage}
        onJoin={handleJoin}
        errorBanner={errorBanner}
      />
    );
  }

  return (
    <MeetingRoomView
      meetingId={meetingId}
      participantId={participantId}
      role={role}
      roomState={roomState}
      assistantState={assistantState}
      muted={muted}
      language={language}
      feed={feed}
      latestLatency={latestLatency}
      latestBargeIn={latestBargeIn}
      errorBanner={errorBanner}
      notesLoading={notesLoading}
      onToggleMute={handleToggleMute}
      onLanguageChange={handleLanguageChange}
      onToggleWakeWord={handleToggleWakeWord}
      onToggleAiMuted={handleToggleAiMuted}
      onInterruptAi={handleInterruptAi}
      onEndMeetingAndNotes={handleEndMeetingAndNotes}
      onLeaveRoom={handleLeaveRoom}
      onSendText={handleSendText}
    />
  );
}
