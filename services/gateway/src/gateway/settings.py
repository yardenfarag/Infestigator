"""Gateway configuration, read from environment variables.

Every field is required and has no default in code. The values live in one place, the ``.env``
file (see ``.env.example``), so a missing variable stops the service at startup with a clear
message instead of running on a guessed value.
"""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class GatewaySettings(BaseSettings):
    """Settings of the gateway service.

    ``BaseSettings`` fills each field from the environment variable of the same name in upper
    case, so ``redis_url`` reads ``REDIS_URL``. Values are validated like any Pydantic model.
    """

    # extra="ignore": the shared .env file also holds variables for other services.
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    log_level: str = Field(description="Lowest log level to output, for example INFO.")
    redis_url: str = Field(description="Connection URL of the Redis used for rate limiting.")
    redis_timeout_seconds: float = Field(
        gt=0, description="Longest time to wait for Redis to connect or to answer one command."
    )
    gateway_rate_limit_per_minute: int = Field(
        gt=0, description="Requests per minute one client may make on average."
    )
    gateway_rate_limit_burst: int = Field(
        gt=0, description="Requests one client may make at once before being slowed down."
    )
    gateway_question_rate_limit_per_minute: int = Field(
        gt=0, description="Typed questions per minute one game session may ask on average."
    )
    gateway_question_rate_limit_burst: int = Field(
        gt=0, description="Typed questions one game session may ask back to back."
    )
    game_service_url: str = Field(
        pattern=r"^https?://", description="Base URL of the game service, without a path."
    )
    game_service_timeout_seconds: float = Field(
        gt=0, description="Longest time to wait for the game service to answer one request."
    )
