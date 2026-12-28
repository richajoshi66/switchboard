import pytest
from pydantic import ValidationError

from switchboard.core.settings import Settings


def test_the_database_url_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SWITCHBOARD_DATABASE_URL", "postgresql+asyncpg://someone@localhost/x")

    url = Settings(_env_file=None).database_url

    assert url is not None
    assert url.get_secret_value().endswith("/x")
    assert "someone" not in repr(url)


def test_a_url_for_another_driver_stops_start_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SWITCHBOARD_DATABASE_URL", "postgresql://someone@localhost/x")

    with pytest.raises(ValidationError, match="asyncpg"):
        Settings(_env_file=None)
