"""Smoke test CLI for local Host/Attendee simulation or live Google Meet dispatch."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

_SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from anmolix_clone.webhook_auth import sign_svix_payload


def _post_webhook(
    client: httpx.Client,
    base_url: str,
    payload: dict,
    webhook_secret: str = "",
) -> dict:
    raw = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if webhook_secret:
        msg_id = f"msg_{uuid.uuid4().hex[:8]}"
        ts = str(int(time.time()))
        sig = sign_svix_payload(webhook_secret, msg_id, ts, raw)
        headers.update(
            {
                "webhook-id": msg_id,
                "webhook-timestamp": ts,
                "webhook-signature": sig,
            }
        )
    resp = client.post(f"{base_url}/webhooks/recall", content=raw, headers=headers)
    if resp.status_code >= 400:
        raise RuntimeError(
            f"POST /webhooks/recall failed ({resp.status_code}): {resp.text}"
        )
    return resp.json()


def _execute_local_smoke(
    client: httpx.Client,
    base_url: str,
    webhook_secret: str,
) -> None:
    health = client.get(f"{base_url}/health")
    health.raise_for_status()
    print("Health:", health.json())

    # Case 1: Host / Admin flow
    host = client.post(
        f"{base_url}/meetings/host",
        json={
            "meeting_url": "https://meet.google.com/smoke-host-1",
            "owner_name": "Diksha",
        },
    ).json()
    print("Host created:", host["meeting_id"], host["bot_display_name"])

    _post_webhook(
        client,
        base_url,
        {
            "event": "bot.status_change",
            "data": {"bot": {"id": host["bot_id"]}, "status": {"code": "in_call_recording"}},
        },
        webhook_secret,
    )
    _post_webhook(
        client,
        base_url,
        {
            "event": "transcript.data",
            "data": {
                "bot_id": host["bot_id"],
                "speaker": "Pavan",
                "text": "Diksha AI, what is our roadmap?",
            },
        },
        webhook_secret,
    )
    _post_webhook(
        client,
        base_url,
        {
            "event": "bot.status_change",
            "data": {"bot": {"id": host["bot_id"]}, "status": {"code": "call_ended"}},
        },
        webhook_secret,
    )
    host_state = client.get(f"{base_url}/meetings/{host['meeting_id']}").json()
    print("Host final:", host_state["status"], "notes:", bool(host_state["notes"]))

    # Case 2: Attendee / Guest flow (waiting room + recording blocked + kicked)
    attendee = client.post(
        f"{base_url}/meetings/attendee",
        json={
            "meeting_url": "https://meet.google.com/smoke-guest-2",
            "owner_name": "Rohan",
        },
    ).json()
    print("Attendee created:", attendee["meeting_id"], attendee["bot_display_name"])

    for status in [
        {"code": "in_waiting_room"},
        {"code": "in_call_not_recording", "sub_code": "recording_permission_denied"},
        {"code": "call_ended", "sub_code": "bot_kicked_from_call"},
    ]:
        _post_webhook(
            client,
            base_url,
            {
                "event": "bot.status_change",
                "data": {"bot": {"id": attendee["bot_id"]}, "status": status},
            },
            webhook_secret,
        )
    att_state = client.get(f"{base_url}/meetings/{attendee['meeting_id']}").json()
    print(
        "Attendee final:",
        att_state["status"],
        "can_record:",
        att_state["can_record"],
        "ended_reason:",
        att_state["ended_reason"],
    )


def run_local_smoke(base_url: str, webhook_secret: str) -> None:
    """Exercise Host + Attendee flows against a running local FastAPI server."""
    with httpx.Client(timeout=15.0) as client:
        _execute_local_smoke(client, base_url, webhook_secret)


def run_in_process_smoke(webhook_secret: str) -> None:
    """Exercise Host + Attendee flows in-process via FastAPI TestClient (no TCP port needed)."""
    from fastapi.testclient import TestClient

    from anmolix_clone.api import create_app
    from anmolix_clone.bedrock_notes import FakeNotesSummarizer
    from anmolix_clone.config import Settings
    from anmolix_clone.context import InMemoryContextRetriever
    from anmolix_clone.qa_engine import FakeQaResponder
    from anmolix_clone.recall_client import FakeRecallClient
    from anmolix_clone.voice import FakeTtsProvider

    app = create_app(
        settings=Settings(
            owner_name="Diksha",
            company_name="Anmolix",
            recall_webhook_secret=webhook_secret,
            use_fake_bedrock=True,
        ),
        recall_client=FakeRecallClient(),
        summarizer=FakeNotesSummarizer(),
        retriever=InMemoryContextRetriever(
            documents=["Anmolix Q1 roadmap focuses on Google Meet host & attendee support."]
        ),
        qa_responder=FakeQaResponder(),
        tts_provider=FakeTtsProvider(),
    )
    with TestClient(app) as client:
        _execute_local_smoke(client, "", webhook_secret)


def run_live_dispatch(base_url: str, role: str, meeting_url: str, owner_name: str) -> None:
    """Dispatch a real Recall.ai bot to a live Google Meet link."""
    endpoint = "/meetings/host" if role == "host" else "/meetings/attendee"
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(
            f"{base_url}{endpoint}",
            json={"meeting_url": meeting_url, "owner_name": owner_name},
        )
        resp.raise_for_status()
        data = resp.json()
        print("Dispatched live bot:", json.dumps(data, indent=2))


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _run_with_ephemeral_server(webhook_secret: str) -> None:
    port = _pick_free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    env.setdefault("ANMOLIX_FAKE_BEDROCK", "true")
    env["RECALL_API_KEY"] = ""
    if webhook_secret:
        env["RECALL_WEBHOOK_SECRET"] = webhook_secret

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "anmolix_clone.api:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.time() + 10.0
        while time.time() < deadline:
            if proc.poll() is not None:
                output = proc.stdout.read().decode("utf-8", errors="replace") if proc.stdout else ""
                raise RuntimeError(f"uvicorn exited early ({proc.returncode}):\n{output}")
            try:
                resp = httpx.get(f"{base_url}/health", timeout=1.0)
                if resp.status_code == 200:
                    break
            except httpx.ConnectError:
                time.sleep(0.15)
        else:
            raise RuntimeError("Local uvicorn server did not become healthy in time")

        run_local_smoke(base_url, webhook_secret)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> None:
    parser = argparse.ArgumentParser(description="Anmolix Meeting Clone E2E Smoke CLI")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--mode", choices=["local", "live"], default="local")
    parser.add_argument(
        "--with-server",
        action="store_true",
        help="Start a temporary local uvicorn server with fakes for local smoke testing",
    )
    parser.add_argument(
        "--in-process",
        action="store_true",
        help="Run local smoke test in-process via FastAPI TestClient without binding a port",
    )
    parser.add_argument("--webhook-secret", default="")
    parser.add_argument("--role", choices=["host", "attendee"], default="host")
    parser.add_argument("--url", default="")
    parser.add_argument("--name", default="Diksha")
    args = parser.parse_args()

    if args.mode == "local":
        if args.in_process:
            run_in_process_smoke(args.webhook_secret)
            return
        if args.with_server:
            _run_with_ephemeral_server(args.webhook_secret)
            return
        try:
            run_local_smoke(args.base_url.rstrip("/"), args.webhook_secret)
        except httpx.ConnectError as exc:
            raise SystemExit(
                f"Could not connect to {args.base_url}. Either start the server first:\n"
                "  ANMOLIX_FAKE_BEDROCK=true .venv/bin/uvicorn anmolix_clone.api:create_app --factory --port 8000\n"
                "or run in-process without starting a server:\n"
                "  .venv/bin/python scripts/smoke_e2e.py --mode local --in-process"
            ) from exc
    else:
        if not args.url:
            raise SystemExit("--url is required in live mode")
        run_live_dispatch(args.base_url.rstrip("/"), args.role, args.url, args.name)


if __name__ == "__main__":
    main()
