"""Settings and `.env` loading."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.config import load_env, settings  # noqa: E402

NAMES = ["ANTHROPIC_API_KEY", "OZYN_MODEL", "OZYN_FAST_MODEL", "OZYN_HEADLESS", "OZYN_MAX_STEPS", "A", "B", "C", "D", "E"]


def clean(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)


def test_load_env_parses_lines(tmp_path, monkeypatch):
    clean(monkeypatch)
    env = tmp_path / ".env"
    env.write_text("# comment\n\nA=plain\nexport B=exported\nC=\"double quoted\"\nD='single quoted'\nE=a=b\n")
    load_env(env)
    import os
    assert os.environ["A"] == "plain"
    assert os.environ["B"] == "exported"
    assert os.environ["C"] == "double quoted"
    assert os.environ["D"] == "single quoted"
    assert os.environ["E"] == "a=b"
    for name in "ABCDE":
        monkeypatch.delenv(name)


def test_load_env_keeps_mismatched_quotes(tmp_path, monkeypatch):
    clean(monkeypatch)
    env = tmp_path / ".env"
    env.write_text("A=\"oops'\n")
    load_env(env)
    import os
    assert os.environ["A"] == "\"oops'"
    monkeypatch.delenv("A")


def test_load_env_does_not_overwrite_existing(tmp_path, monkeypatch):
    clean(monkeypatch)
    monkeypatch.setenv("A", "from-shell")
    env = tmp_path / ".env"
    env.write_text("A=from-file\n")
    load_env(env)
    import os
    assert os.environ["A"] == "from-shell"


def test_load_env_missing_file_is_fine(tmp_path):
    load_env(tmp_path / "nope.env")


def test_settings_defaults(monkeypatch):
    clean(monkeypatch)
    config = settings()
    assert config.api_key == ""
    assert config.model == "claude-sonnet-5-5"
    assert config.fast_model == config.model
    assert config.headless is True  # headless unless OZYN_HEADLESS=0
    assert config.max_steps == 50


def test_settings_read_environment_at_call_time(monkeypatch):
    clean(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setenv("OZYN_MODEL", "big")
    monkeypatch.setenv("OZYN_HEADLESS", "0")
    monkeypatch.setenv("OZYN_MAX_STEPS", "7")
    config = settings()
    assert (config.api_key, config.model, config.fast_model, config.headless, config.max_steps) == ("k", "big", "big", False, 7)
    monkeypatch.setenv("OZYN_FAST_MODEL", "small")
    assert settings().fast_model == "small"


def test_headless_is_on_unless_the_variable_says_zero(monkeypatch):
    clean(monkeypatch)
    for value, expected in [("1", True), ("", True), ("0", False), ("false", False)]:
        monkeypatch.setenv("OZYN_HEADLESS", value)
        assert settings().headless is expected
