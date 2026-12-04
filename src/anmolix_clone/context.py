"""Context retrieval abstraction (Bedrock Knowledge Bases + local fallback)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class ContextRetriever(Protocol):
    """Fetches grounded context snippets for the represented user/company."""

    def retrieve(self, query: str, owner_name: str, top_k: int = 4) -> list[str]:
        """Return relevant text chunks for a question."""
        ...


class BedrockKnowledgeBaseRetriever:
    """Retrieves context from AWS Bedrock Knowledge Bases via `bedrock-agent-runtime`."""

    def __init__(
        self,
        knowledge_base_id: str,
        region_name: str = "ap-south-1",
        agent_client: Any | None = None,
    ) -> None:
        if not knowledge_base_id:
            raise ValueError("BEDROCK_KB_ID must be set to use BedrockKnowledgeBaseRetriever")
        self._kb_id = knowledge_base_id
        self._region_name = region_name
        self._client = agent_client

    def _get_client(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client(
                "bedrock-agent-runtime", region_name=self._region_name
            )
        return self._client

    def retrieve(self, query: str, owner_name: str, top_k: int = 4) -> list[str]:
        if not query.strip():
            return []
        resp = self._get_client().retrieve(
            knowledgeBaseId=self._kb_id,
            retrievalQuery={"text": f"[{owner_name}] {query}"},
            retrievalConfiguration={
                "vectorSearchConfiguration": {
                    "numberOfResults": top_k,
                    # Fail closed: only chunks tagged with this owner or marked
                    # shared are visible. Untagged documents are never returned.
                    "filter": {
                        "orClause": [
                            {"equals": {"key": "owner", "value": owner_name}},
                            {"equals": {"key": "visibility", "value": "shared"}},
                        ]
                    },
                }
            },
        )
        chunks: list[str] = []
        for item in resp.get("retrievalResults", []):
            text = str(item.get("content", {}).get("text", "")).strip()
            if text:
                chunks.append(text)
        return chunks


@dataclass
class InMemoryContextRetriever:
    """Keyword-matching local context store for development and tests."""

    documents: list[str] = field(default_factory=list)  # shared: visible to every clone
    owner_documents: dict[str, list[str]] = field(default_factory=dict)  # private, keyed by owner

    def _visible_documents(self, owner_name: str) -> list[str]:
        """Shared documents plus only this owner's private documents."""
        private = self.owner_documents.get(owner_name.strip().lower(), [])
        return [*self.documents, *private]

    def retrieve(self, query: str, owner_name: str, top_k: int = 4) -> list[str]:
        tokens = {
            t.strip("?,!.:\"'").lower()
            for t in query.split()
            if len(t.strip("?,!.:\"'")) >= 3
        }
        if not tokens:
            return []
        scored: list[tuple[int, str]] = []
        for doc in self._visible_documents(owner_name):
            lowered = doc.lower()
            overlap = sum(1 for tok in tokens if tok in lowered)
            if overlap > 0:
                scored.append((overlap, doc))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [doc for _, doc in scored[:top_k]]
