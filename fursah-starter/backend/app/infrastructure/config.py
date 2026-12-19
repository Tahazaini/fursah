from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = PROJECT_ROOT / "backend"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FURSAH_",
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    evaluation_time: AwareDatetime | None = None
    model_name: str = "google/gemma-4-26b-a4b-it:free"
    model_api_key: str = Field(default="", repr=False)
    openrouter_api_key: str = Field(default="", validation_alias="OPENROUTER_API_KEY", repr=False)
    embedding_model: str = "baai/bge-m3"
    reasoning_effort: Literal["none", "low", "medium", "high"] = "none"
    retrieval_top_k: int = Field(default=8, ge=1, le=20)
    model_timeout_seconds: int = Field(default=40, gt=0)
    workflow_timeout_seconds: int = Field(default=90, gt=0)
    max_workflow_steps: int = Field(default=8, gt=0)

    data_dir: Path = PROJECT_ROOT / "data"
    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    trace_jsonl_path: str = ""

    phoenix_enabled: bool = False
    phoenix_endpoint: str = "http://localhost:6006/v1/traces"
    phoenix_project: str = "fursah"
    phoenix_instrument: str = "auto"

    @field_validator("reasoning_effort", mode="before")
    @classmethod
    def normalize_reasoning_effort(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("evaluation_time", mode="before")
    @classmethod
    def empty_time_means_live(cls, value):
        return None if value == "" else value

    def resolve_evaluation_time(self) -> datetime:
        """Capture once per discovery request; preserve timezone-aware instants."""
        return self.evaluation_time or datetime.now(UTC)

    @field_validator("data_dir")
    @classmethod
    def resolve_data_dir(cls, value: Path) -> Path:
        return value if value.is_absolute() else PROJECT_ROOT / value

    @property
    def allowed_origin_list(self) -> list[str]:
        return [item.strip() for item in self.allowed_origins.split(",") if item.strip()]

    @property
    def effective_api_key(self) -> str:
        return self.model_api_key.strip() or self.openrouter_api_key.strip()


def get_settings() -> Settings:
    """The settings from the environment and backend/.env."""
    return Settings()
