import { useEffect, useRef, useState } from "react";

function generateRoomSlug() {
  const words = ["atlas", "nexus", "pulse", "orbit", "spark", "ridge"];
  const w = words[Math.floor(Math.random() * words.length)];
  const num = Math.floor(1000 + Math.random() * 9000);
  return `anmolix-${w}-${num}`;
}

export default function LobbyView({
  meetingId,
  setMeetingId,
  speaker,
  setSpeaker,
  role,
  setRole,
  language,
  setLanguage,
  onJoin,
  joining = false,
  errorBanner,
}) {
  const [testingMic, setTestingMic] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [micError, setMicError] = useState("");
  const testStreamRef = useRef(null);
  const testCtxRef = useRef(null);
  const rafRef = useRef(null);

  const stopMicTest = () => {
    if (rafRef.current) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (testCtxRef.current) {
      void testCtxRef.current.close();
      testCtxRef.current = null;
    }
    if (testStreamRef.current) {
      testStreamRef.current.getTracks().forEach((t) => t.stop());
      testStreamRef.current = null;
    }
    setTestingMic(false);
    setMicLevel(0);
  };

  useEffect(() => {
    return () => stopMicTest();
  }, []);

  const toggleMicTest = async () => {
    if (testingMic) {
      stopMicTest();
      return;
    }
    setMicError("");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      testStreamRef.current = stream;
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      testCtxRef.current = ctx;

      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);

      const data = new Uint8Array(analyser.frequencyBinCount);
      setTestingMic(true);

      const tick = () => {
        analyser.getByteTimeDomainData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i += 1) {
          const v = (data[i] - 128) / 128;
          sum += v * v;
        }
        const rms = Math.sqrt(sum / data.length);
        setMicLevel(Math.min(100, Math.round(rms * 420)));
        rafRef.current = requestAnimationFrame(tick);
      };
      tick();
    } catch (err) {
      setMicError(`Microphone unavailable: ${err.message}`);
      stopMicTest();
    }
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!speaker.trim() || !meetingId.trim()) return;
    stopMicTest();
    onJoin();
  };

  return (
    <div className="lobby-shell">
      <div className="lobby-card">
        <div className="lobby-brand">
          <div className="brand-mark">A</div>
          <div>
            <h1>Anmolix Meet</h1>
            <p>In-house AI meeting room with KB-grounded voice & notes</p>
          </div>
        </div>

        {(errorBanner || micError) && (
          <div className="banner-error">{errorBanner || micError}</div>
        )}

        <form className="lobby-form" onSubmit={handleSubmit}>
          <label className="field">
            <span>Your Name</span>
            <input
              type="text"
              placeholder="e.g. Diksha"
              value={speaker}
              onChange={(e) => setSpeaker(e.target.value)}
              required
            />
          </label>

          <label className="field">
            <span>Room ID</span>
            <div className="input-with-btn">
              <input
                type="text"
                placeholder="e.g. anmolix-sync-4821"
                value={meetingId}
                onChange={(e) => setMeetingId(e.target.value)}
                required
              />
              <button
                type="button"
                className="btn-subtle"
                onClick={() => setMeetingId(generateRoomSlug())}
              >
                Generate Room
              </button>
            </div>
          </label>

          <div className="field">
            <span>Role</span>
            <div className="segmented-control">
              <button
                type="button"
                className={role === "host" ? "seg-btn active" : "seg-btn"}
                onClick={() => setRole("host")}
              >
                <strong>Host</strong>
                <small>Controls AI settings &amp; notes</small>
              </button>
              <button
                type="button"
                className={role === "attendee" ? "seg-btn active" : "seg-btn"}
                onClick={() => setRole("attendee")}
              >
                <strong>Guest</strong>
                <small>Speak, barge-in &amp; view notes</small>
              </button>
            </div>
          </div>

          <label className="field">
            <span>Spoken Language</span>
            <select value={language} onChange={(e) => setLanguage(e.target.value)}>
              <option value="auto">Auto (English &amp; Hindi)</option>
              <option value="en">Indian English (en-IN)</option>
              <option value="hi">Hindi (hi-IN)</option>
            </select>
          </label>

          <div className="mic-preview-box">
            <div className="mic-preview-top">
              <span className="mic-preview-label">
                {testingMic ? "Microphone live — speak to verify level" : "Pre-join Audio Check"}
              </span>
              <button
                type="button"
                className="btn-subtle btn-xs"
                onClick={toggleMicTest}
              >
                {testingMic ? "Stop Test" : "Test Mic"}
              </button>
            </div>
            <div className="mic-meter-track">
              <div className="mic-meter-fill" style={{ width: `${micLevel}%` }} />
            </div>
          </div>

          <button
            type="submit"
            className="btn-join"
            disabled={joining || !speaker.trim() || !meetingId.trim()}
          >
            {joining ? "Joining Meeting Room..." : "Join Meeting Room"}
          </button>
        </form>
      </div>
    </div>
  );
}
