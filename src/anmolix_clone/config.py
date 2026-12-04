"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    """Configuration for the Anmolix meeting clone orchestrator."""

    owner_name: str = "Anmolix User"
    company_name: str = "Anmolix"
    aws_region: str = "ap-south-1"
    bedrock_model_id: str = "in.anthropic.claude-haiku-4-5-20251001-v1:0"
    bedrock_kb_id: str = ""
    bedrock_guardrail_id: str = ""
    bedrock_guardrail_version: str = "DRAFT"
    polly_region: str = "ap-south-1"
    polly_aws_access_key_id: str = ""
    polly_aws_secret_access_key: str = ""
    polly_default_gender: str = "female"
    polly_default_language: str = "en"
    dynamodb_table_name: str = ""
    s3_bucket_name: str = ""
    recall_api_key: str = ""
    recall_webhook_secret: str = ""
    recall_base_url: str = "https://us-west-2.recall.ai/api/v1"
    public_webhook_base_url: str = ""
    slack_webhook_url: str = ""
    waiting_room_timeout_seconds: int = 300
    qa_cooldown_seconds: int = 3
    use_fake_bedrock: bool = False

    def bot_name_for(self, owner_name: str | None = None) -> str:
        """Return `{Name} AI` used both as Google Meet display name and wake trigger."""
        resolved = (owner_name or self.owner_name).strip() or self.owner_name
        return f"{resolved} AI"

    @property
    def bot_display_name(self) -> str:
        """Default display name for the configured owner."""
        return self.bot_name_for(self.owner_name)

    def join_disclosure_message(self, owner_name: str | None = None) -> str:
        """Chat/voice disclosure message stating AI stand-in identity."""
        resolved = (owner_name or self.owner_name).strip() or self.owner_name
        bot_name = self.bot_name_for(resolved)
        return (
            f"Hi everyone — I am {bot_name}, an AI meeting stand-in "
            f"attending on behalf of {resolved} ({self.company_name}). I take meeting notes "
            f"and answer only when addressed as '{bot_name}', and I will "
            f"never make commitments on dates, money, or decisions."
        )

    @classmethod
    def from_env(cls) -> Settings:
        """Build settings from environment variables (auto-loading `.env` if present)."""
        try:
            from dotenv import load_dotenv

            load_dotenv(override=False)
        except ImportError:
            pass

        return cls(
            owner_name=os.getenv("ANMOLIX_OWNER_NAME", "Anmolix User"),
            company_name=os.getenv("ANMOLIX_COMPANY_NAME", "Anmolix"),
            aws_region=os.getenv("AWS_REGION", "ap-south-1"),
            bedrock_model_id=os.getenv(
                "BEDROCK_MODEL_ID", "in.anthropic.claude-haiku-4-5-20251001-v1:0"
            ),
            bedrock_kb_id=os.getenv("BEDROCK_KB_ID", ""),
            bedrock_guardrail_id=os.getenv("BEDROCK_GUARDRAIL_ID", ""),
            bedrock_guardrail_version=os.getenv("BEDROCK_GUARDRAIL_VERSION", "DRAFT"),
            polly_region=os.getenv("POLLY_REGION", os.getenv("AWS_REGION", "ap-south-1")),
            polly_aws_access_key_id=os.getenv("POLLY_AWS_ACCESS_KEY_ID", ""),
            polly_aws_secret_access_key=os.getenv("POLLY_AWS_SECRET_ACCESS_KEY", ""),
            polly_default_gender=os.getenv("POLLY_DEFAULT_GENDER", "female"),
            polly_default_language=os.getenv("POLLY_DEFAULT_LANGUAGE", "en"),
            dynamodb_table_name=os.getenv("DYNAMODB_TABLE_NAME", ""),
            s3_bucket_name=os.getenv("S3_BUCKET_NAME", ""),
            recall_api_key=os.getenv("RECALL_API_KEY", ""),
            recall_webhook_secret=os.getenv("RECALL_WEBHOOK_SECRET", ""),
            recall_base_url=os.getenv(
                "RECALL_BASE_URL", "https://us-west-2.recall.ai/api/v1"
            ),
            public_webhook_base_url=os.getenv("PUBLIC_WEBHOOK_BASE_URL", ""),
            slack_webhook_url=os.getenv("SLACK_WEBHOOK_URL", ""),
            waiting_room_timeout_seconds=int(
                os.getenv("ANMOLIX_WAITING_ROOM_TIMEOUT_SECONDS", "300")
            ),
            qa_cooldown_seconds=int(os.getenv("ANMOLIX_QA_COOLDOWN_SECONDS", "3")),
            use_fake_bedrock=os.getenv("ANMOLIX_FAKE_BEDROCK", "false").lower()
            == "true",
        )
