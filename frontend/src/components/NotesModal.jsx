export default function NotesModal({
  notes,
  markdown,
  onCopyMarkdown,
  onDownloadMarkdown,
  copiedMd,
  onBackToLobby,
  onCloseToRoom,
  stillConnected,
}) {
  if (!notes) return null;

  return (
    <div className="notes-view-shell">
      <div className="notes-brief-card">
        <div className="notes-brief-header">
          <div>
            <div className="brief-kicker">Executive Meeting Brief</div>
            <h1>{notes.meetingId}</h1>
            <p className="brief-meta">
              Generated {new Date(notes.generatedAtIso).toLocaleString()} · Model{" "}
              <code>{notes.modelId}</code>
            </p>
          </div>
          <div className="notes-brief-actions">
            <button type="button" className="btn-subtle" onClick={onCopyMarkdown}>
              {copiedMd ? "Copied Markdown" : "Copy Markdown"}
            </button>
            <button type="button" className="btn-primary" onClick={onDownloadMarkdown}>
              Download .md
            </button>
            {stillConnected && (
              <button type="button" className="btn-subtle" onClick={onCloseToRoom}>
                Return to Room
              </button>
            )}
            <button type="button" className="btn-subtle" onClick={onBackToLobby}>
              Back to Lobby
            </button>
          </div>
        </div>

        <div className="notes-section summary-card">
          <h2>Summary</h2>
          <p>{notes.summary}</p>
        </div>

        <div className="notes-columns">
          <div className="notes-section">
            <h2>Key Decisions</h2>
            <ul>
              {(notes.keyDecisions?.length ? notes.keyDecisions : ["None recorded"]).map(
                (item, idx) => (
                  <li key={idx}>{item}</li>
                )
              )}
            </ul>
          </div>

          <div className="notes-section">
            <h2>Action Items</h2>
            <ul>
              {(notes.actionItems?.length ? notes.actionItems : ["None recorded"]).map(
                (item, idx) => (
                  <li key={idx}>{item}</li>
                )
              )}
            </ul>
          </div>

          <div className="notes-section">
            <h2>Open Questions</h2>
            <ul>
              {(notes.openQuestions?.length ? notes.openQuestions : ["None recorded"]).map(
                (item, idx) => (
                  <li key={idx}>{item}</li>
                )
              )}
            </ul>
          </div>
        </div>

        {markdown && (
          <details className="raw-md-toggle">
            <summary>Preview Raw Markdown</summary>
            <pre>{markdown}</pre>
          </details>
        )}
      </div>
    </div>
  );
}
