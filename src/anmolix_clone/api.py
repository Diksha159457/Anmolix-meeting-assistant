"""FastAPI entrypoint for the Anmolix AI meeting clone orchestrator."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request

logger = logging.getLogger(__name__)
from pydantic import BaseModel, Field

from anmolix_clone.bedrock_notes import (
    BedrockConverseSummarizer,
    FakeNotesSummarizer,
    NotesSummarizer,
)
from anmolix_clone.config import Settings
from anmolix_clone.context import (
    BedrockKnowledgeBaseRetriever,
    ContextRetriever,
    InMemoryContextRetriever,
)
from anmolix_clone.models import MeetingNotes, MeetingSession
from anmolix_clone.notifications import OwnerNotifier, SlackWebhookNotifier
from anmolix_clone.observability import CloudWatchEmfLogger
from anmolix_clone.qa_engine import (
    BedrockQaResponder,
    FakeQaResponder,
    MeetingQaCoordinator,
    QaResponder,
)
from anmolix_clone.recall_client import FakeRecallClient, HttpRecallClient, RecallBotClient
from anmolix_clone.service import MeetingCloneService
from anmolix_clone.storage import InMemoryMeetingStore, MeetingStore
from anmolix_clone.storage_aws import AwsDynamoS3MeetingStore
from anmolix_clone.voice import FakeTtsProvider, PollyTtsProvider, TextToSpeechProvider
from anmolix_clone.webhook_auth import WebhookVerificationError, verify_recall_signature


class JoinMeetingRequest(BaseModel):
    """Request payload to dispatch the AI stand-in to a Google Meet call."""

    meeting_url: str = Field(..., min_length=1)
    owner_name: str | None = None
    meeting_id: str | None = None


class NotesResponse(BaseModel):
    """Serialized structured meeting notes."""

    meeting_id: str
    summary: str
    key_points: list[str]
    action_items: list[str]
    open_questions: list[str]
    model_id: str
    input_tokens: int
    output_tokens: int


class SessionResponse(BaseModel):
    """Serialized meeting session state."""

    meeting_id: str
    meeting_url: str
    bot_id: str
    owner_name: str
    bot_display_name: str
    role: str
    status: str
    status_sub_code: str
    disclosure_sent: bool
    can_record: bool
    chat_enabled: bool
    ended_reason: str
    utterance_count: int
    qa_turns_count: int
    notes: NotesResponse | None = None


def _serialize_notes(notes: MeetingNotes) -> NotesResponse:
    return NotesResponse(
        meeting_id=notes.meeting_id,
        summary=notes.summary,
        key_points=notes.key_points,
        action_items=notes.action_items,
        open_questions=notes.open_questions,
        model_id=notes.model_id,
        input_tokens=notes.input_tokens,
        output_tokens=notes.output_tokens,
    )


def _serialize_session(session: MeetingSession) -> SessionResponse:
    return SessionResponse(
        meeting_id=session.meeting_id,
        meeting_url=session.meeting_url,
        bot_id=session.bot_id,
        owner_name=session.owner_name,
        bot_display_name=session.bot_display_name,
        role=session.role.value,
        status=session.status.value,
        status_sub_code=session.status_sub_code,
        disclosure_sent=session.disclosure_sent,
        can_record=session.can_record,
        chat_enabled=session.chat_enabled,
        ended_reason=session.ended_reason,
        utterance_count=len(session.utterances),
        qa_turns_count=len(session.qa_turns),
        notes=_serialize_notes(session.notes) if session.notes else None,
    )


def create_app(
    settings: Settings | None = None,
    recall_client: RecallBotClient | None = None,
    summarizer: NotesSummarizer | None = None,
    notifier: OwnerNotifier | None = None,
    store: MeetingStore | None = None,
    retriever: ContextRetriever | None = None,
    qa_responder: QaResponder | None = None,
    tts_provider: TextToSpeechProvider | None = None,
) -> FastAPI:
    """Build and wire the FastAPI application."""
    cfg = settings or Settings.from_env()
    recall = recall_client or (
        HttpRecallClient(cfg.recall_api_key, cfg.recall_base_url)
        if cfg.recall_api_key
        else FakeRecallClient()
    )
    notes_summarizer = summarizer or (
        FakeNotesSummarizer()
        if cfg.use_fake_bedrock
        else BedrockConverseSummarizer(
            model_id=cfg.bedrock_model_id,
            region_name=cfg.aws_region,
        )
    )
    owner_notifier = notifier or SlackWebhookNotifier(cfg.slack_webhook_url)
    metrics = CloudWatchEmfLogger()
    resolved_store: MeetingStore = store or (
        AwsDynamoS3MeetingStore(
            table_name=cfg.dynamodb_table_name,
            bucket_name=cfg.s3_bucket_name,
            region_name=cfg.aws_region,
        )
        if cfg.dynamodb_table_name and cfg.s3_bucket_name
        else InMemoryMeetingStore()
    )
    resolved_retriever: ContextRetriever = retriever or (
        BedrockKnowledgeBaseRetriever(
            knowledge_base_id=cfg.bedrock_kb_id,
            region_name=cfg.aws_region,
        )
        if cfg.bedrock_kb_id
        else InMemoryContextRetriever()
    )
    resolved_qa_responder: QaResponder = qa_responder or (
        FakeQaResponder()
        if cfg.use_fake_bedrock
        else BedrockQaResponder(
            model_id=cfg.bedrock_model_id,
            region_name=cfg.aws_region,
            guardrail_id=cfg.bedrock_guardrail_id,
            guardrail_version=cfg.bedrock_guardrail_version,
        )
    )
    resolved_tts: TextToSpeechProvider = tts_provider or (
        PollyTtsProvider(
            region_name=cfg.polly_region,
            aws_access_key_id=cfg.polly_aws_access_key_id,
            aws_secret_access_key=cfg.polly_aws_secret_access_key,
            default_gender=cfg.polly_default_gender,
            default_language=cfg.polly_default_language,
        )
        if cfg.polly_aws_access_key_id or not cfg.use_fake_bedrock
        else FakeTtsProvider()
    )
    qa_coordinator = MeetingQaCoordinator(
        retriever=resolved_retriever,
        responder=resolved_qa_responder,
        tts=resolved_tts,
        recall_client=recall,
        notifier=owner_notifier,
        metrics=metrics,
        company_name=cfg.company_name,
        cooldown_seconds=cfg.qa_cooldown_seconds,
        voice_gender=cfg.polly_default_gender,
        voice_language=cfg.polly_default_language,
    )
    service = MeetingCloneService(
        settings=cfg,
        recall_client=recall,
        summarizer=notes_summarizer,
        store=resolved_store,
        notifier=owner_notifier,
        metrics=metrics,
        qa_coordinator=qa_coordinator,
    )

    app = FastAPI(title="Anmolix AI Meeting Clone", version="0.4.0")
    app.state.service = service

    @app.get("/health")
    def health() -> dict[str, str]:
        return {
            "status": "ok",
            "region": cfg.aws_region,
            "model_id": cfg.bedrock_model_id,
        }

    @app.post("/meetings/host", response_model=SessionResponse)
    def join_host_meeting(body: JoinMeetingRequest) -> SessionResponse:
        session = service.start_host_meeting(
            meeting_url=body.meeting_url,
            meeting_id=body.meeting_id,
            admin_name=body.owner_name,
        )
        return _serialize_session(session)

    @app.post("/meetings/attendee", response_model=SessionResponse)
    def join_attendee_meeting(body: JoinMeetingRequest) -> SessionResponse:
        session = service.start_attendee_meeting(
            meeting_url=body.meeting_url,
            meeting_id=body.meeting_id,
            attendee_name=body.owner_name,
        )
        return _serialize_session(session)

    @app.post("/webhooks/recall")
    async def recall_webhook(request: Request) -> dict[str, Any]:
        raw_body = await request.body()
        if cfg.recall_webhook_secret:
            try:
                verify_recall_signature(
                    secret=cfg.recall_webhook_secret,
                    headers=request.headers,
                    body=raw_body,
                )
            except WebhookVerificationError as exc:
                raise HTTPException(status_code=401, detail=str(exc)) from exc

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc

        try:
            session = service.handle_recall_webhook(payload)
        except Exception as exc:
            logger.exception("Error processing Recall webhook")
            raise HTTPException(
                status_code=500, detail=f"{type(exc).__name__}: {exc}"
            ) from exc

        return {
            "accepted": session is not None,
            "meeting_id": session.meeting_id if session else None,
            "status": session.status.value if session else None,
            "ended_reason": session.ended_reason if session else None,
        }

    @app.post("/meetings/{meeting_id}/notes", response_model=NotesResponse)
    def generate_notes(meeting_id: str) -> NotesResponse:
        try:
            notes = service.finalize_notes(meeting_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _serialize_notes(notes)

    @app.get("/meetings/{meeting_id}", response_model=SessionResponse)
    def get_meeting(meeting_id: str) -> SessionResponse:
        try:
            session = service.get_session(meeting_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _serialize_session(session)

    return app
