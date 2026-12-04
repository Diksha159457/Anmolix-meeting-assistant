"""AWS Bedrock Converse streaming summarizer for Step 1 meeting notes."""

from __future__ import annotations

import json
import re
from typing import Any, Protocol

from anmolix_clone.models import MeetingNotes, TranscriptUtterance

NOTES_SYSTEM_PROMPT = """You are an accurate executive meeting note-taker for {owner_name}.
Analyze the meeting transcript and produce ONLY valid JSON with this exact schema:
{{
  "summary": "2-4 sentence factual summary of what happened",
  "key_points": ["concise bullet point"],
  "action_items": ["Owner: task (only if explicitly stated in transcript)"],
  "open_questions": ["unresolved question raised in the meeting"]
}}

Rules:
- Base every item strictly on the provided transcript.
- Never invent commitments, dates, pricing, or owners that were not explicitly spoken.
- If a list has no items, return [].
- Output raw JSON only, without prose before or after.
"""


class NotesSummarizer(Protocol):
    """Interface for turning a meeting transcript into structured notes."""

    def summarize(
        self,
        meeting_id: str,
        utterances: list[TranscriptUtterance],
        owner_name: str,
    ) -> MeetingNotes:
        """Summarize transcript utterances into structured MeetingNotes."""
        ...


def _extract_json_object(raw_text: str) -> str:
    """Extract JSON from optional fences or surrounding prose."""
    text = raw_text.strip()
    match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL)
    if match:
        text = match.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def _parse_notes_json(
    meeting_id: str,
    raw_text: str,
    model_id: str,
    input_tokens: int,
    output_tokens: int,
) -> MeetingNotes:
    cleaned = _extract_json_object(raw_text)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        return MeetingNotes(
            meeting_id=meeting_id,
            summary=raw_text.strip() or "Summary generated in unstructured format.",
            model_id=model_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
    if not isinstance(payload, dict):
        return MeetingNotes(
            meeting_id=meeting_id,
            summary=raw_text.strip(),
            model_id=model_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
    return MeetingNotes(
        meeting_id=meeting_id,
        summary=str(payload.get("summary", "")).strip(),
        key_points=[str(x) for x in payload.get("key_points", [])],
        action_items=[str(x) for x in payload.get("action_items", [])],
        open_questions=[str(x) for x in payload.get("open_questions", [])],
        model_id=model_id,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


class BedrockConverseSummarizer:
    """Generates structured meeting notes via Bedrock Runtime converse_stream."""

    def __init__(
        self,
        model_id: str,
        region_name: str = "us-east-1",
        bedrock_client: Any | None = None,
    ) -> None:
        self._model_id = model_id
        self._region_name = region_name
        self._client = bedrock_client

    def _get_client(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client(
                "bedrock-runtime", region_name=self._region_name
            )
        return self._client

    def summarize(
        self,
        meeting_id: str,
        utterances: list[TranscriptUtterance],
        owner_name: str,
    ) -> MeetingNotes:
        if not utterances:
            return MeetingNotes(
                meeting_id=meeting_id,
                summary="No transcript utterances were captured during this meeting.",
                model_id=self._model_id,
            )

        transcript_text = "\n".join(u.format_line() for u in utterances)
        response = self._get_client().converse_stream(
            modelId=self._model_id,
            system=[{"text": NOTES_SYSTEM_PROMPT.format(owner_name=owner_name)}],
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "text": (
                                "Generate structured notes from this meeting transcript:\n\n"
                                f"{transcript_text}"
                            )
                        }
                    ],
                }
            ],
            inferenceConfig={"temperature": 0.1, "maxTokens": 1500},
        )

        text_chunks: list[str] = []
        input_tokens = 0
        output_tokens = 0

        for event in response.get("stream", []):
            if "contentBlockDelta" in event:
                delta = event["contentBlockDelta"].get("delta", {})
                if "text" in delta:
                    text_chunks.append(delta["text"])
            elif "metadata" in event:
                usage = event["metadata"].get("usage", {})
                input_tokens = int(usage.get("inputTokens", input_tokens))
                output_tokens = int(usage.get("outputTokens", output_tokens))

        raw_output = "".join(text_chunks)
        return _parse_notes_json(
            meeting_id=meeting_id,
            raw_text=raw_output,
            model_id=self._model_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )


class FakeNotesSummarizer:
    """Deterministic local summarizer for tests and offline runs."""

    def summarize(
        self,
        meeting_id: str,
        utterances: list[TranscriptUtterance],
        owner_name: str,
    ) -> MeetingNotes:
        if not utterances:
            return MeetingNotes(
                meeting_id=meeting_id,
                summary="No transcript utterances were captured during this meeting.",
                model_id="fake-local-summarizer",
            )
        speakers = sorted({u.speaker for u in utterances})
        return MeetingNotes(
            meeting_id=meeting_id,
            summary=(
                f"Captured {len(utterances)} utterances from "
                f"{', '.join(speakers)} for {owner_name}."
            ),
            key_points=[u.format_line() for u in utterances[:3]],
            action_items=[],
            open_questions=[],
            model_id="fake-local-summarizer",
        )
