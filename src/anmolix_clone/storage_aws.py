"""AWS DynamoDB + S3 implementation of MeetingStore."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from anmolix_clone.models import (
    BotStatus,
    MeetingNotes,
    MeetingRole,
    MeetingSession,
    TranscriptUtterance,
)


def _format_notes_markdown(session: MeetingSession) -> str:
    """Render human-readable Markdown notes for S3 archival and email/Slack sharing."""
    assert session.notes is not None
    notes = session.notes
    lines = [
        f"# Meeting Notes: {session.meeting_id}",
        f"- **Representing:** {session.owner_name} ({session.role.value})",
        f"- **Bot Name:** {session.bot_display_name}",
        f"- **Status:** {session.status.value} ({session.ended_reason or 'active'})",
        f"- **Model:** `{notes.model_id}`",
        "",
        "## Summary",
        notes.summary,
        "",
        "## Key Points",
        *([f"- {p}" for p in notes.key_points] or ["- None"]),
        "",
        "## Action Items",
        *([f"- {a}" for a in notes.action_items] or ["- None"]),
        "",
        "## Open Questions",
        *([f"- {q}" for q in notes.open_questions] or ["- None"]),
    ]
    return "\n".join(lines) + "\n"


def _serialize_utterances_jsonl(utterances: list[TranscriptUtterance]) -> str:
    return "\n".join(
        json.dumps(
            {
                "speaker": u.speaker,
                "text": u.text,
                "timestamp_ms": u.timestamp_ms,
                "is_final": u.is_final,
            }
        )
        for u in utterances
    )


def _deserialize_utterances_jsonl(raw: str) -> list[TranscriptUtterance]:
    utterances: list[TranscriptUtterance] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        item = json.loads(line)
        utterances.append(
            TranscriptUtterance(
                speaker=str(item["speaker"]),
                text=str(item["text"]),
                timestamp_ms=int(item.get("timestamp_ms", 0)),
                is_final=bool(item.get("is_final", True)),
            )
        )
    return utterances


class AwsDynamoS3MeetingStore:
    """Persists session metadata in DynamoDB and transcripts/notes in S3.

    Expected DynamoDB table schema:
    - Partition key: `meeting_id` (S)
    - GSI `bot_id-index`: partition key `bot_id` (S)
    - GSI `status-index`: partition key `status` (S)
    """

    def __init__(
        self,
        table_name: str,
        bucket_name: str,
        region_name: str = "ap-south-1",
        dynamodb_table: Any | None = None,
        s3_client: Any | None = None,
        s3_prefix: str = "meetings",
    ) -> None:
        self._table_name = table_name
        self._bucket_name = bucket_name
        self._region_name = region_name
        self._table = dynamodb_table
        self._s3 = s3_client
        self._prefix = s3_prefix.strip("/")

    def _get_table(self) -> Any:
        if self._table is None:
            import boto3

            resource = boto3.resource("dynamodb", region_name=self._region_name)
            self._table = resource.Table(self._table_name)
        return self._table

    def _get_s3(self) -> Any:
        if self._s3 is None:
            import boto3

            self._s3 = boto3.client("s3", region_name=self._region_name)
        return self._s3

    def _transcript_key(self, meeting_id: str) -> str:
        return f"{self._prefix}/{meeting_id}/transcript.jsonl"

    def _notes_json_key(self, meeting_id: str) -> str:
        return f"{self._prefix}/{meeting_id}/notes.json"

    def _notes_md_key(self, meeting_id: str) -> str:
        return f"{self._prefix}/{meeting_id}/notes.md"

    def save(self, session: MeetingSession) -> None:
        s3 = self._get_s3()
        transcript_key = ""
        if session.utterances:
            transcript_key = self._transcript_key(session.meeting_id)
            s3.put_object(
                Bucket=self._bucket_name,
                Key=transcript_key,
                Body=_serialize_utterances_jsonl(session.utterances).encode("utf-8"),
                ContentType="application/x-ndjson",
            )

        notes_key = ""
        if session.notes is not None:
            notes_key = self._notes_json_key(session.meeting_id)
            notes_payload = {
                "meeting_id": session.notes.meeting_id,
                "summary": session.notes.summary,
                "key_points": session.notes.key_points,
                "action_items": session.notes.action_items,
                "open_questions": session.notes.open_questions,
                "model_id": session.notes.model_id,
                "input_tokens": session.notes.input_tokens,
                "output_tokens": session.notes.output_tokens,
                "generated_at": session.notes.generated_at.isoformat(),
            }
            s3.put_object(
                Bucket=self._bucket_name,
                Key=notes_key,
                Body=json.dumps(notes_payload, indent=2).encode("utf-8"),
                ContentType="application/json",
            )
            s3.put_object(
                Bucket=self._bucket_name,
                Key=self._notes_md_key(session.meeting_id),
                Body=_format_notes_markdown(session).encode("utf-8"),
                ContentType="text/markdown; charset=utf-8",
            )

        item: dict[str, Any] = {
            "meeting_id": session.meeting_id,
            "meeting_url": session.meeting_url,
            "bot_id": session.bot_id,
            "owner_name": session.owner_name,
            "bot_display_name": session.bot_display_name,
            "role": session.role.value,
            "status": session.status.value,
            "status_sub_code": session.status_sub_code,
            "disclosure_sent": session.disclosure_sent,
            "can_record": session.can_record,
            "chat_enabled": session.chat_enabled,
            "waiting_room_entered_at": (
                session.waiting_room_entered_at.isoformat()
                if session.waiting_room_entered_at
                else ""
            ),
            "ended_reason": session.ended_reason,
            "utterance_count": len(session.utterances),
            "s3_transcript_key": transcript_key,
            "s3_notes_key": notes_key,
            "created_at": session.created_at.isoformat(),
            "updated_at": session.updated_at.isoformat(),
        }
        self._get_table().put_item(Item=item)

    def _hydrate_session(self, item: dict[str, Any]) -> MeetingSession:
        s3 = self._get_s3()
        utterances: list[TranscriptUtterance] = []
        tx_key = str(item.get("s3_transcript_key") or "")
        if tx_key:
            obj = s3.get_object(Bucket=self._bucket_name, Key=tx_key)
            utterances = _deserialize_utterances_jsonl(obj["Body"].read().decode("utf-8"))

        notes: MeetingNotes | None = None
        notes_key = str(item.get("s3_notes_key") or "")
        if notes_key:
            obj = s3.get_object(Bucket=self._bucket_name, Key=notes_key)
            data = json.loads(obj["Body"].read().decode("utf-8"))
            notes = MeetingNotes(
                meeting_id=str(data["meeting_id"]),
                summary=str(data["summary"]),
                key_points=[str(x) for x in data.get("key_points", [])],
                action_items=[str(x) for x in data.get("action_items", [])],
                open_questions=[str(x) for x in data.get("open_questions", [])],
                model_id=str(data.get("model_id", "")),
                input_tokens=int(data.get("input_tokens", 0)),
                output_tokens=int(data.get("output_tokens", 0)),
                generated_at=datetime.fromisoformat(data["generated_at"]),
            )

        waiting_raw = str(item.get("waiting_room_entered_at") or "")
        return MeetingSession(
            meeting_id=str(item["meeting_id"]),
            meeting_url=str(item["meeting_url"]),
            bot_id=str(item["bot_id"]),
            owner_name=str(item.get("owner_name", "Anmolix User")),
            bot_display_name=str(item.get("bot_display_name", "Anmolix User AI")),
            role=MeetingRole(str(item.get("role", "host"))),
            status=BotStatus.from_recall_code(str(item.get("status", "created"))),
            status_sub_code=str(item.get("status_sub_code", "")),
            disclosure_sent=bool(item.get("disclosure_sent", False)),
            can_record=bool(item.get("can_record", True)),
            chat_enabled=bool(item.get("chat_enabled", True)),
            waiting_room_entered_at=(
                datetime.fromisoformat(waiting_raw) if waiting_raw else None
            ),
            ended_reason=str(item.get("ended_reason", "")),
            utterances=utterances,
            notes=notes,
            created_at=datetime.fromisoformat(str(item["created_at"])),
            updated_at=datetime.fromisoformat(str(item["updated_at"])),
        )

    def get_by_meeting_id(self, meeting_id: str) -> MeetingSession | None:
        resp = self._get_table().get_item(Key={"meeting_id": meeting_id})
        item = resp.get("Item")
        return self._hydrate_session(item) if item else None

    def get_by_bot_id(self, bot_id: str) -> MeetingSession | None:
        resp = self._get_table().query(
            IndexName="bot_id-index",
            KeyConditionExpression="bot_id = :b",
            ExpressionAttributeValues={":b": bot_id},
            Limit=1,
        )
        items = resp.get("Items", [])
        return self._hydrate_session(items[0]) if items else None

    def list_waiting_room(self) -> list[MeetingSession]:
        resp = self._get_table().query(
            IndexName="status-index",
            KeyConditionExpression="#s = :st",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":st": BotStatus.IN_WAITING_ROOM.value},
        )
        return [self._hydrate_session(item) for item in resp.get("Items", [])]
