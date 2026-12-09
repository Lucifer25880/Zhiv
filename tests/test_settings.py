"""配置层：缺必填项必须快速失败，敏感值不能明文泄漏。"""

import pytest
from pydantic import ValidationError

from zhivai.core.settings import Settings, get_settings


def test_missing_database_url_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有 DATABASE_URL 时构造 Settings 就该报错，而不是等到第一个请求。"""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_secret_is_not_leaked_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "mysql+asyncmy://u:p@127.0.0.1:3306/db")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert "p@127.0.0.1" not in repr(settings)
    assert settings.database_url.get_secret_value().startswith("mysql+asyncmy://")


def test_env_must_be_known_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "mysql+asyncmy://u:p@127.0.0.1:3306/db")
    monkeypatch.setenv("ENV", "staging")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_get_settings_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "mysql+asyncmy://u:p@127.0.0.1:3306/db")
    get_settings.cache_clear()
    assert get_settings() is get_settings()
    get_settings.cache_clear()
