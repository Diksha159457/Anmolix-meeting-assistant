"""Svix / Recall.ai webhook signature verification using Python stdlib."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from typing import Mapping


class WebhookVerificationError(ValueError):
    """Raised when a Recall.ai webhook fails signature or replay checks."""


def _decode_secret(secret: str) -> bytes:
    """Decode `whsec_<base64>` secret or raw UTF-8 secret."""
    raw = secret.strip()
    if raw.startswith("whsec_"):
        raw = raw[len("whsec_") :]
        return base64.b64decode(raw)
    return raw.encode("utf-8")


def sign_svix_payload(
    secret: str,
    msg_id: str,
    timestamp: str,
    body: bytes,
) -> str:
    """Compute a Svix `v1,<base64>` signature header value."""
    key = _decode_secret(secret)
    signed_content = f"{msg_id}.{timestamp}.".encode("utf-8") + body
    digest = hmac.new(key, signed_content, hashlib.sha256).digest()
    return f"v1,{base64.b64encode(digest).decode('ascii')}"


def verify_recall_signature(
    secret: str,
    headers: Mapping[str, str],
    body: bytes,
    tolerance_seconds: int = 300,
    now_epoch: int | None = None,
) -> None:
    """Verify Svix/Recall webhook headers (`webhook-*` or `svix-*`)."""
    if not secret:
        return

    lowered = {k.lower(): v for k, v in headers.items()}
    msg_id = lowered.get("webhook-id") or lowered.get("svix-id") or ""
    timestamp = lowered.get("webhook-timestamp") or lowered.get("svix-timestamp") or ""
    sig_header = lowered.get("webhook-signature") or lowered.get("svix-signature") or ""

    if not msg_id or not timestamp or not sig_header:
        raise WebhookVerificationError("Missing Recall webhook signature headers")

    try:
        ts_int = int(timestamp)
    except ValueError as exc:
        raise WebhookVerificationError("Invalid webhook timestamp header") from exc

    current = int(time.time()) if now_epoch is None else now_epoch
    if abs(current - ts_int) > tolerance_seconds:
        raise WebhookVerificationError("Webhook timestamp outside replay tolerance")

    expected = sign_svix_payload(secret, msg_id, timestamp, body)
    expected_sig = expected.split(",", 1)[1]

    for candidate in sig_header.split():
        if "," not in candidate:
            continue
        version, sig_value = candidate.split(",", 1)
        if version == "v1" and hmac.compare_digest(expected_sig, sig_value):
            return

    raise WebhookVerificationError("Invalid Recall webhook signature")
