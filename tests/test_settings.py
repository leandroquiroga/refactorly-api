from __future__ import annotations

from pathlib import Path

import pytest

from app.config.settings import Settings

ENV_EXAMPLE = Path(__file__).parent.parent / ".env.example"


@pytest.fixture
def clean_env(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name, raising=False)


def test_env_example_loads_as_is(clean_env):
    loaded = Settings(_env_file=ENV_EXAMPLE)

    assert loaded.DEFAULT_PROVIDER == "gemini"
    assert loaded.GEMINI_MODELS == ["gemini-3.5-flash-lite"]


@pytest.mark.parametrize(
    "value",
    ["http://a.com,http://b.com", '["http://a.com", "http://b.com"]'],
)
def test_lists_accept_commas_and_json(clean_env, monkeypatch, value):
    monkeypatch.setenv("CORS_ORIGINS", value)

    assert Settings(_env_file=None).CORS_ORIGINS == ["http://a.com", "http://b.com"]


def test_leftover_variables_are_ignored(clean_env, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("DEFAULT_MODEL=gpt-4o\n")

    Settings(_env_file=env_file)


def test_empty_model_list_is_rejected(clean_env, monkeypatch):
    monkeypatch.setenv("GEMINI_MODELS", "")

    with pytest.raises(ValueError):
        Settings(_env_file=None)
