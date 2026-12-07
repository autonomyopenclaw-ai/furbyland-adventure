import os

import pytest

from furbyland_adventure.config import load_settings
from furbyland_adventure.dotenv import load_dotenv
from furbyland_adventure.errors import ConfigError


def test_total_chapters_allows_unlimited_and_a_bounded_length(monkeypatch):
    assert load_settings().total_chapters == 0
    monkeypatch.setenv("ADVENTURE_TOTAL_CHAPTERS", "5")
    assert load_settings().total_chapters == 5
    monkeypatch.setenv("ADVENTURE_TOTAL_CHAPTERS", "3")
    assert load_settings().total_chapters == 3
    monkeypatch.setenv("ADVENTURE_TOTAL_CHAPTERS", "50")
    assert load_settings().total_chapters == 50


@pytest.mark.parametrize("raw", ["1", "2", "51", "-1"])
def test_total_chapters_rejects_out_of_range(monkeypatch, raw):
    monkeypatch.setenv("ADVENTURE_TOTAL_CHAPTERS", raw)
    with pytest.raises(ConfigError):
        load_settings()


def test_username_defaults_to_the_queen():
    settings = load_settings()
    assert settings.username == "QueenOfFurbies"
    assert settings.search_fallback is False
    assert settings.max_reads == 100
    assert settings.voting == "poll"
    assert settings.poll_minutes == 1440
    assert settings.no_votes == "random"


def test_username_at_sign_is_stripped(monkeypatch):
    monkeypatch.setenv("ADVENTURE_USERNAME", "@hero_name")
    assert load_settings().username == "hero_name"


def test_bad_username_is_rejected(monkeypatch):
    monkeypatch.setenv("ADVENTURE_USERNAME", "has a space")
    with pytest.raises(ConfigError):
        load_settings()


def test_selection_and_flags(monkeypatch):
    monkeypatch.setenv("ADVENTURE_SELECTION", "random")
    monkeypatch.setenv("ADVENTURE_NO_REPLIES", "skip")
    monkeypatch.setenv("ADVENTURE_CREDIT_MENTIONS", "yes")
    monkeypatch.setenv("ADVENTURE_SPLIT_LONG", "false")
    settings = load_settings()
    assert settings.selection == "random"
    assert settings.no_replies == "skip"
    assert settings.credit_mentions is True
    assert settings.split_long is False


def test_unknown_selection_is_rejected(monkeypatch):
    monkeypatch.setenv("ADVENTURE_SELECTION", "newest")
    with pytest.raises(ConfigError):
        load_settings()


def test_dotenv_does_not_override_existing_variables(monkeypatch, tmp_path):
    monkeypatch.delenv("ADVENTURE_SKIP_DOTENV", raising=False)
    monkeypatch.setenv("X_API_KEY", "already")
    env_file = tmp_path / ".env"
    env_file.write_text(
        'X_API_KEY=fromfile\nADVENTURE_USERNAME="hero"\nexport ADVENTURE_SELECTION=random\n',
        encoding="utf-8",
    )
    load_dotenv(env_file)
    assert os.environ["X_API_KEY"] == "already"
    assert os.environ["ADVENTURE_USERNAME"] == "hero"
    assert os.environ["ADVENTURE_SELECTION"] == "random"
