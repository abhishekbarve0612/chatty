"""Runtime settings, read from environment variables prefixed with CHATTY_."""

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CHATTY_", env_file=".env", extra="ignore")

    # "fake" needs no credentials and is used for tests and offline UI work.
    provider: Literal["fake", "anthropic"] = "fake"
    model: str = "claude-opus-5-5"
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

    @property
    def db_path(self) -> Path:
        return self.data_dir / "chatty.sqlite3"

    @property
    def board_path(self) -> Path:
        return self.data_dir / "on_my_mind.json"
