"""Structured JSON logging and CloudWatch Embedded Metric Format (EMF) emitter."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable


class CloudWatchEmfLogger:
    """Emits CloudWatch EMF metrics as structured JSON log lines.

    In ECS Fargate or AWS Lambda, CloudWatch Logs automatically extracts metrics
    under `_aws.CloudWatchMetrics` without extra PutMetricData API calls.
    """

    def __init__(
        self,
        namespace: str = "Anmolix/MeetingClone",
        service_name: str = "meeting-clone-orchestrator",
        sink: Callable[[str], None] | None = None,
    ) -> None:
        self._namespace = namespace
        self._service_name = service_name
        self._logger = logging.getLogger("anmolix_clone.metrics")
        self._sink = sink or self._logger.info

    def emit_metric(
        self,
        metrics: dict[str, tuple[float | int, str]],
        dimensions: dict[str, str] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Emit one EMF payload.

        `metrics` maps metric name -> (value, unit), e.g. `{"LatencyMs": (120, "Milliseconds")}`.
        """
        dim_map = {"Service": self._service_name, **(dimensions or {})}
        payload: dict[str, Any] = {
            "_aws": {
                "Timestamp": int(time.time() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": self._namespace,
                        "Dimensions": [list(dim_map.keys())],
                        "Metrics": [
                            {"Name": name, "Unit": unit}
                            for name, (_, unit) in metrics.items()
                        ],
                    }
                ],
            },
            **dim_map,
            **{name: value for name, (value, _) in metrics.items()},
            **(extra or {}),
        }
        self._sink(json.dumps(payload, default=str))
        return payload

    def record_notes_generated(
        self,
        meeting_id: str,
        role: str,
        model_id: str,
        latency_ms: float,
        input_tokens: int,
        output_tokens: int,
    ) -> dict[str, Any]:
        """Record Bedrock notes generation latency and token usage."""
        return self.emit_metric(
            metrics={
                "NotesGenerationLatencyMs": (round(latency_ms, 2), "Milliseconds"),
                "BedrockInputTokens": (input_tokens, "Count"),
                "BedrockOutputTokens": (output_tokens, "Count"),
            },
            dimensions={"Role": role, "ModelId": model_id},
            extra={"meeting_id": meeting_id, "event": "notes_generated"},
        )

    def record_lifecycle_event(
        self,
        meeting_id: str,
        role: str,
        event_type: str,
    ) -> dict[str, Any]:
        """Record a lifecycle counter such as waiting_in_lobby or removed_by_host."""
        return self.emit_metric(
            metrics={"LifecycleEventCount": (1, "Count")},
            dimensions={"Role": role, "EventType": event_type},
            extra={"meeting_id": meeting_id, "event": event_type},
        )
