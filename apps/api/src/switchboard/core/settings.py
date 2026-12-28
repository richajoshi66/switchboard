"""Application settings.

This is the only module allowed to read the process environment. The rule is
enforced by ``scripts/check_architecture.py`` (``env-only-in-settings``).
"""

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed configuration, read from ``SWITCHBOARD_*`` variables and a local ``.env``."""

    model_config = SettingsConfigDict(
        env_prefix="SWITCHBOARD_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    # postgresql+asyncpg://user@host:port/name. Used by the migrations.
    database_url: SecretStr | None = None
    # The database the tests may write to. CI sets it; on a laptop the tests start
    # the project-local cluster of scripts/dev_db.py when it is not set.
    test_database_url: SecretStr | None = None

    # The voice agent sends this as a bearer token. Without it the API refuses to start.
    service_token: SecretStr | None = Field(default=None, min_length=24)

    # Opens the staff console. Without it the console's routes refuse everyone.
    staff_token: SecretStr | None = Field(default=None, min_length=24)

    @field_validator("database_url", "test_database_url")
    @classmethod
    def _uses_the_async_driver(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith("postgresql+asyncpg://"):
            raise ValueError("must start with postgresql+asyncpg://")
        return value
