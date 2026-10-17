"""Runtime settings, read from environment variables prefixed with CHATTY_."""

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Kinds of model work; each can run on its own model (see Settings.model_for).
Role = Literal["speaker", "memory", "judge", "careful"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CHATTY_", env_file=".env", extra="ignore")

    # "fake" needs no credentials and is used for tests and offline UI work.
    provider: Literal["fake", "anthropic"] = "fake"
    # The speaker: the model that writes every reply.
    model: str = "claude-opus-5-5"
    # Background memory work (consolidation, summaries). Defaults to the speaker model.
    memory_model: str | None = None
    memory_effort: Literal["low", "medium", "high"] = "low"
    # Grades eval scenarios (python -m chatty.evals --live). Defaults to the speaker model.
    judge_model: str | None = None
    # Replies when a message suggests a crisis. Defaults to the speaker model; set a
    # stronger one if you like. careful_effort applies either way.
    careful_model: str | None = None
    # Which care-notice resources to show (see care.py). Others get an international list.
    region: str = "IN"
    # A light drifting mood per character (mood.py). Off makes every turn start neutral.
    mood: bool = True
    # Associative recall (embeddings.py): "auto" uses the local model when the
    # embeddings extra is installed; "off"; "hash" (tests); or a fastembed model name.
    embeddings: str = "auto"
    # Read from the environment or .env. When unset, the SDK falls back to its own
    # resolution (for example an `ant auth login` profile).
    anthropic_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("CHATTY_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"),
    )
    # Everyday turns stay fast; delicate turns may be raised one level (see rhythm.py).
    effort: Literal["low", "medium", "high"] = "low"
    careful_effort: Literal["low", "medium", "high"] = "medium"
    # Server-side refusal fallback. Ignored for models that do not support it.
    fallbacks: bool = True
    # Covers any adaptive thinking plus the visible reply. Brevity comes from the prompt.
    max_output_tokens: int = Field(default=2048, ge=256)

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    data_dir: Path = Path("data")
    timezone: str = "UTC"

    # A gap this long ends the current conversation; the next message starts a new one.
    session_gap_minutes: int = Field(default=30, ge=1)
    # Approximate character budget for current-session turns sent to the speaker.
    recent_context_chars: int = Field(default=12_000, ge=1_000)
    # Raw transcripts are kept after a conversation ends for a window that depends on
    # how deep the conversation was (see retention.py), never longer than this.
    max_retention_hours: int = Field(default=72, ge=1)
    max_message_chars: int = Field(default=8_000, ge=100)

    def model_for(self, role: Role) -> str:
        if role == "memory":
            return self.memory_model or self.model
        if role == "judge":
            return self.judge_model or self.model
        if role == "careful":
            return self.careful_model or self.model
        return self.model

    @property
    def db_path(self) -> Path:
        return self.data_dir / "chatty.sqlite3"

    @property
    def board_path(self) -> Path:
        return self.data_dir / "on_my_mind.json"
