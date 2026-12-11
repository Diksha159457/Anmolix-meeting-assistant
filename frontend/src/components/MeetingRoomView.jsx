import { useEffect, useState } from "react";

const STATUS_BADGE = {
  disconnected: { label: "Reconnecting", cls: "pill-muted" },
  listening: { label: "Listening", cls: "pill-green" },
  hearing: { label: "Hearing", cls: "pill-amber" },
  thinking: { label: "Thinking", cls: "pill-blue" },
  speaking: { label: "AI Speaking", cls: "pill-purple" },
  muted: { label: "AI Muted", cls: "pill-muted" },
};

function getInitials(name) {
  const parts = String(name || "?")
    .trim()
    .split(/\s+/);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return parts[0].slice(0, 2).toUpperCase();
}

function formatDuration(totalSeconds) {
  const mins = Math.floor(totalSeconds / 60);
  const secs = totalSeconds % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function formatTimeShort(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

export default function MeetingRoomView({
  meetingId,
  participantId,
  role,
  roomState,
  assistantState,
  muted,
  language,
  feed,
  latestLatency,
  latestBargeIn,
  audioBlocked,
  errorBanner,
  notesLoading,
  onEnableAudio,
  onToggleMute,
  onLanguageChange,
  onToggleWakeWord,
  onToggleAiMuted,
  onInterruptAi,
  onEndMeetingAndNotes,
  onLeaveRoom,
  onSendText,
}) {
  const [drawerTab, setDrawerTab] = useState("transcript");
  const [inviteCopied, setInviteCopied] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [textInput, setTextInput] = useState("");

  const isHost = role === "host";
  const participants = roomState?.participants || [];
  const aiName = roomState?.aiName || "Anmolix AI";
  const requireWakeWord = Boolean(roomState?.requireWakeWord);
  const aiMuted = Boolean(roomState?.aiMuted);
  const statusInfo = STATUS_BADGE[aiMuted ? "muted" : assistantState] || STATUS_BADGE.listening;

  useEffect(() => {
    const startMs = roomState?.createdAt ? Date.parse(roomState.createdAt) : Date.now();
    const update = () => {
      setElapsedSec(Math.max(0, Math.floor((Date.now() - startMs) / 1000)));
    };
    update();
    const timer = setInterval(update, 1000);
    return () => clearInterval(timer);
  }, [roomState?.createdAt]);

  const handleCopyInvite = async () => {
    const url = `${window.location.origin}/?room=${encodeURIComponent(meetingId)}`;
    try {
      await navigator.clipboard.writeText(url);
      setInviteCopied(true);
      setTimeout(() => setInviteCopied(false), 1800);
    } catch {
      // Clipboard fallback
    }
  };

  const handleFormSubmit = (e) => {
    e.preventDefault();
    const trimmed = textInput.trim();
    if (!trimmed) return;
    onSendText(trimmed);
    setTextInput("");
  };

  const tileCount = participants.length + 1;
  const gridClass =
    tileCount <= 2 ? "stage-grid stage-cols-2" : "stage-grid stage-cols-auto";

  return (
    <div className="room-shell">
      <header className="room-topbar">
        <div className="topbar-left">
          <div className="brand-mark-sm">A</div>
          <div className="room-id-group">
            <span className="room-title">{meetingId}</span>
            <button type="button" className="btn-copy-invite" onClick={handleCopyInvite}>
              {inviteCopied ? "Copied Invite!" : "Copy Invite"}
            </button>
          </div>
        </div>

        <div className="topbar-right">
          <span className="timer-chip">{formatDuration(elapsedSec)}</span>
          <span className="count-chip">
            {participants.length} {participants.length === 1 ? "participant" : "participants"}
          </span>
          <span className={`ai-status-pill ${statusInfo.cls}`}>
            <span className="status-dot" />
            {statusInfo.label}
          </span>
          <button
            type="button"
            className={drawerTab === "diagnostics" ? "btn-diag active" : "btn-diag"}
            onClick={() =>
              setDrawerTab((t) => (t === "diagnostics" ? "transcript" : "diagnostics"))
            }
          >
            Diagnostics
          </button>
        </div>
      </header>

      {errorBanner && <div className="room-alert">{errorBanner}</div>}
      {audioBlocked && (
        <div className="room-alert" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "12px" }}>
          <span>Browser paused AI audio playback (autoplay policy).</span>
          <button type="button" className="btn-subtle btn-xs" onClick={onEnableAudio}>
            Enable AI Voice
          </button>
        </div>
      )}

      <div className="room-workspace">
        <main className="stage-area">
          <div className={gridClass}>
            {participants.map((p) => {
              const isSelf = p.id === participantId;
              return (
                <div
                  key={p.id}
                  className={`participant-tile ${p.speaking ? "is-speaking" : ""}`}
                >
                  <div className="tile-top-badges">
                    <span className={p.role === "host" ? "role-badge host" : "role-badge guest"}>
                      {p.roleLabel}
                    </span>
                    {p.muted && <span className="mic-badge-muted">Muted</span>}
                  </div>

                  <div className="avatar-ring">
                    <div className={`avatar-circle ${p.role === "host" ? "av-host" : "av-guest"}`}>
                      {getInitials(p.name)}
                    </div>
                  </div>

                  <div className="tile-footer">
                    <span className="tile-name">
                      {p.name} {isSelf ? "(You)" : ""}
                    </span>
                    {p.speaking && <span className="speaking-tag">Speaking</span>}
                  </div>
                </div>
              );
            })}

            <div
              className={`participant-tile ai-tile ${
                !aiMuted && assistantState === "speaking" ? "is-ai-speaking" : ""
              } ${!aiMuted && assistantState === "thinking" ? "is-ai-thinking" : ""}`}
            >
              <div className="tile-top-badges">
                <span className="role-badge ai">AI Assistant</span>
                <span className="kb-pill-sm">
                  {aiMuted ? "AI Muted" : requireWakeWord ? `Wake: "${aiName}"` : "KB Grounded"}
                </span>
              </div>

              <div className="avatar-ring">
                <div className="avatar-circle av-ai">AI</div>
              </div>

              <div className="ai-waveform" aria-hidden="true">
                <span className={assistantState === "speaking" && !aiMuted ? "bar active" : "bar"} />
                <span className={assistantState === "speaking" && !aiMuted ? "bar active" : "bar"} />
                <span className={assistantState === "speaking" && !aiMuted ? "bar active" : "bar"} />
                <span className={assistantState === "speaking" && !aiMuted ? "bar active" : "bar"} />
                <span className={assistantState === "speaking" && !aiMuted ? "bar active" : "bar"} />
              </div>

              <div className="tile-footer">
                <span className="tile-name">{aiName}</span>
                <span className="ai-sub-status">{statusInfo.label}</span>
              </div>
            </div>
          </div>
        </main>

        <aside className="side-drawer">
          <div className="drawer-tabs">
            <button
              type="button"
              className={drawerTab === "transcript" ? "drawer-tab active" : "drawer-tab"}
              onClick={() => setDrawerTab("transcript")}
            >
              Transcript
            </button>
            <button
              type="button"
              className={drawerTab === "diagnostics" ? "drawer-tab active" : "drawer-tab"}
              onClick={() => setDrawerTab("diagnostics")}
            >
              Diagnostics (T0→T7)
            </button>
          </div>

          {drawerTab === "transcript" ? (
            <div className="drawer-body transcript-body">
              <div className="chat-feed">
                {feed.length === 0 && (
                  <div className="empty-drawer">
                    <p>Conversation transcript appears here in real time.</p>
                    <small>
                      Try asking: &ldquo;What is Anmolix&apos;s tech stack?&rdquo; or &ldquo;What is our pricing?&rdquo;
                    </small>
                  </div>
                )}
                {feed.map((item) => (
                  <div
                    key={item.id}
                    className={`chat-msg ${item.kind === "assistant" ? "msg-ai" : "msg-human"}`}
                  >
                    <div className="msg-avatar">
                      {item.kind === "assistant" ? "AI" : getInitials(item.speaker)}
                    </div>
                    <div className="msg-content">
                      <div className="msg-header">
                        <span className="msg-author">
                          {item.attributedSpeaker || item.speaker}
                        </span>
                        <span className="msg-time">{formatTimeShort(item.timestampIso)}</span>
                        {item.kind === "assistant" && item.interrupted && (
                          <span className="tag tag-warn">Interrupted</span>
                        )}
                        {item.kind === "assistant" && !item.streaming && !item.interrupted && (
                          <span className={item.grounded ? "tag tag-ok" : "tag tag-warn"}>
                            {item.grounded ? "KB Verified" : "Not in KB"}
                          </span>
                        )}
                        {item.cacheHit && (
                          <span className="tag tag-cache">Cached</span>
                        )}
                      </div>
                      <p className="msg-text">{item.text}</p>
                      {item.kbChunks && item.kbChunks.length > 0 && (
                        <div className="msg-sources">
                          {item.kbChunks.map((c, idx) => (
                            <span key={idx} className="source-pill">
                              {c.title} · {Math.round((c.score || 0) * 100)}%
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              <form className="chat-composer" onSubmit={handleFormSubmit}>
                <input
                  type="text"
                  placeholder="Ask or message the room..."
                  value={textInput}
                  onChange={(e) => setTextInput(e.target.value)}
                />
                <button type="submit" disabled={!textInput.trim()}>
                  Send
                </button>
              </form>
            </div>
          ) : (
            <div className="drawer-body diagnostics-body">
              {!latestLatency ? (
                <div className="empty-drawer">
                  <p>No turn telemetry yet.</p>
                  <small>Speak or send a question to capture T0→T7 timings.</small>
                </div>
              ) : (
                <div className="diag-stack">
                  <div className="diag-hero">
                    <span>E2E to First Audio (T7)</span>
                    <strong>
                      {latestLatency.stageDurationsMs.e2eFirstAudioTx !== null
                        ? `${latestLatency.stageDurationsMs.e2eFirstAudioTx} ms`
                        : "n/a"}
                    </strong>
                  </div>
                  <dl className="diag-table">
                    <div>
                      <dt>T0→T1 (CPU STT)</dt>
                      <dd>{latestLatency.stageDurationsMs.stt ?? "-"} ms</dd>
                    </div>
                    <div>
                      <dt>T1→T2 (KB Retrieval)</dt>
                      <dd>{latestLatency.stageDurationsMs.kbRetrieval ?? "-"} ms</dd>
                    </div>
                    <div>
                      <dt>T2→T3 (Bedrock TTFT)</dt>
                      <dd>{latestLatency.stageDurationsMs.llmFirstToken ?? "-"} ms</dd>
                    </div>
                    <div>
                      <dt>T3→T4 (First Sentence)</dt>
                      <dd>{latestLatency.stageDurationsMs.firstSentence ?? "-"} ms</dd>
                    </div>
                    <div>
                      <dt>T5→T6 (Polly Synth)</dt>
                      <dd>{latestLatency.stageDurationsMs.ttsFirstSentence ?? "-"} ms</dd>
                    </div>
                    <div>
                      <dt>Cache Status</dt>
                      <dd>{latestLatency.cacheHit ? `HIT (${latestLatency.cacheHit})` : "MISS"}</dd>
                    </div>
                    <div>
                      <dt>Model</dt>
                      <dd>{latestLatency.modelId}</dd>
                    </div>
                    <div>
                      <dt>KB Chunks</dt>
                      <dd>
                        {latestLatency.kbChunksUsed} ({latestLatency.kbSource})
                      </dd>
                    </div>
                    <div>
                      <dt>Tokens (in / out)</dt>
                      <dd>
                        {latestLatency.inputTokens} / {latestLatency.outputTokens}
                      </dd>
                    </div>
                  </dl>
                </div>
              )}

              {latestBargeIn && (
                <div className="bargein-card">
                  <strong>Last Barge-In Stop</strong>
                  <span>
                    Backend {latestBargeIn.backendStopMs} ms + Flush {latestBargeIn.clientFlushMs}{" "}
                    ms = <b>{latestBargeIn.totalStopMs} ms</b> ({latestBargeIn.at})
                  </span>
                </div>
              )}
            </div>
          )}
        </aside>
      </div>

      <footer className="call-dock-wrap">
        <div className="call-dock">
          <button
            type="button"
            className={muted ? "dock-btn dock-warn" : "dock-btn"}
            onClick={onToggleMute}
          >
            {muted ? "Unmute Mic" : "Mute Mic"}
          </button>

          <select
            className="dock-select"
            aria-label="Spoken Language"
            value={language}
            onChange={(e) => onLanguageChange(e.target.value)}
          >
            <option value="auto">Lang: Auto</option>
            <option value="en">Lang: EN</option>
            <option value="hi">Lang: HI</option>
          </select>

          <button
            type="button"
            className={requireWakeWord ? "dock-btn dock-active" : "dock-btn"}
            disabled={!isHost}
            title={
              isHost
                ? `Require "${aiName}" wake phrase`
                : "Host only: only the Host can toggle wake-word mode"
            }
            onClick={() => onToggleWakeWord(!requireWakeWord)}
          >
            {requireWakeWord ? `Wake: ${aiName}` : "Wake: Always On"}
          </button>

          <button
            type="button"
            className={aiMuted ? "dock-btn dock-warn" : "dock-btn"}
            disabled={!isHost}
            title={
              isHost
                ? "Mute or unmute AI voice in this room"
                : "Host only: only the Host can mute the AI assistant"
            }
            onClick={() => onToggleAiMuted(!aiMuted)}
          >
            {aiMuted ? "Unmute AI" : "Mute AI"}
          </button>

          <button
            type="button"
            className="dock-btn"
            disabled={!isHost}
            title={
              isHost
                ? "Immediately stop AI speech"
                : "Host only button — speak directly to barge in naturally"
            }
            onClick={onInterruptAi}
          >
            Interrupt AI
          </button>

          {isHost ? (
            <button
              type="button"
              className="dock-btn dock-end"
              disabled={notesLoading}
              onClick={onEndMeetingAndNotes}
            >
              {notesLoading ? "Generating Notes..." : "End Meeting & Notes"}
            </button>
          ) : (
            <button type="button" className="dock-btn dock-end" onClick={onLeaveRoom}>
              Leave Room
            </button>
          )}
        </div>
      </footer>
    </div>
  );
}
