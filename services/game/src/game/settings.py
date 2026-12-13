"""Game service configuration, read from environment variables.

Every field is required and has no default in code. The values live in one place, the ``.env``
file (see ``.env.example``), so a missing variable stops the service at startup with a clear
message instead of running on a guessed value.
"""

from pathlib import Path
from typing import Final

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DATABASE_URL_PREFIX: Final = "postgresql+asyncpg://"
"""How the database URL must start: Postgres, through the asyncpg driver."""


class GameSettings(BaseSettings):
    """Settings of the game service."""

    # extra="ignore": the shared .env file also holds variables for other services.
    # env_parse_none_str: an empty value (OPENROUTER_API_KEY=) means "not set".
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", env_parse_none_str=""
    )

    log_level: str = Field(description="Lowest log level to output, for example INFO.")
    game_database_url: str = Field(
        description="Connection URL of the game's Postgres. Starts with postgresql+asyncpg://"
    )
    database_timeout_seconds: float = Field(
        gt=0, description="Longest time to wait for Postgres to connect or to run one statement."
    )
    game_port: int = Field(gt=0, lt=65536, description="Port the game service listens on.")
    content_dir: Path = Field(description="Folder that holds the content YAML files.")
    openrouter_api_key: SecretStr | None = Field(
        description=(
            "OpenRouter API key. May be empty: the game then runs without language models, "
            "interview cards show plain facts and typed questions are unavailable."
        )
    )
    openrouter_base_url: str = Field(description="Base URL of the OpenRouter API.")
    llm_timeout_seconds: float = Field(
        gt=0, description="Longest time to wait for one language-model call."
    )
    llm_deadline_seconds: float = Field(
        gt=0,
        description=(
            "Longest time one card or typed question may wait for language models in total, "
            "however many calls it needs. Keep it below the gateway's GAME_SERVICE_TIMEOUT_SECONDS."
        ),
    )
    session_token_budget: int = Field(
        gt=0, description="Most language-model tokens one game session may use."
    )

    @field_validator("game_database_url")
    @classmethod
    def _url_names_the_async_driver(cls, value: str) -> str:
        """Reject a URL for another driver, with a message that says what to write instead.

        The error does not repeat the URL, because it contains the database password.
        """
        if not value.startswith(DATABASE_URL_PREFIX):
            raise ValueError(f"GAME_DATABASE_URL must start with {DATABASE_URL_PREFIX}")
        return value
