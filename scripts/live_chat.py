"""Interactive live test: you type as a participant; the clone answers with real Llama + Polly."""
import os
import subprocess
import sys
import time
from pathlib import Path

os.environ["ANMOLIX_FAKE_BEDROCK"] = "false"
sys.path.insert(0, str(Path(__file__).parent))

from fastapi.testclient import TestClient

from anmolix_clone.api import create_app
from anmolix_clone.config import Settings
from anmolix_clone.context import InMemoryContextRetriever
from anmolix_clone.recall_client import FakeRecallClient
from smoke_e2e import _post_webhook

cfg = Settings.from_env()
SECRET = getattr(cfg, "recall_webhook_secret", "") or os.getenv("RECALL_WEBHOOK_SECRET", "")

recall = FakeRecallClient()
retriever = InMemoryContextRetriever(
    documents=[
        "Q1 priority: launch the AI meeting clone to internal users by end of January.",
        "The meeting clone runs on AWS Bedrock in the Mumbai region.",
    ],
    owner_documents={
        "diksha": ["Diksha is the founding engineer building the meeting clone at Anmolix."],
    },
)
client = TestClient(create_app(settings=cfg, recall_client=recall, retriever=retriever))

m = client.post(
    "/meetings/host",
    json={"meeting_url": "https://meet.google.com/live-chat", "owner_name": "Diksha"},
).json()
_post_webhook(client, "", {"event": "bot.status_change",
    "data": {"bot": {"id": m["bot_id"]}, "status": {"code": "in_call_recording"}}}, SECRET)

print("Type what a participant says. Address the clone as 'Diksha AI'. Type 'end' to finish.\n")
n = 0
while True:
    text = input("You (as Pavan): ").strip()
    if text.lower() == "end":
        break
    audio_before = len(recall.sent_audio)
    t = time.time()
    _post_webhook(client, "", {"event": "transcript.data",
        "data": {"bot_id": m["bot_id"], "speaker": "Pavan", "text": text}}, SECRET)
    took = time.time() - t
    state = client.get(f"/meetings/{m['meeting_id']}").json()
    reply = state.get("qa_turns", [])
    if len(recall.sent_audio) > audio_before:
        n += 1
        path = f"/tmp/clone_reply_{n}.mp3"
        Path(path).write_bytes(recall.sent_audio[-1][1])
        print(f"   [clone replied in {took:.1f}s, playing audio]")
        subprocess.run(["afplay", path])
    else:
        print(f"   [no spoken reply, {took:.1f}s]  (not addressed, cooldown, or voice failed)")

_post_webhook(client, "", {"event": "bot.status_change",
    "data": {"bot": {"id": m["bot_id"]}, "status": {"code": "call_ended"}}}, SECRET)
final = client.get(f"/meetings/{m['meeting_id']}").json()
print("\nNotes:", final.get("notes"))
