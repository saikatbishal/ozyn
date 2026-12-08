"""Settings, read from the environment (and a git-ignored `.env` at the repo root)."""

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = "claude-sonnet-5-5"


def load_env(path=None):
    """Reads KEY=value lines from `.env` into os.environ. Variables that are already set win."""
    env_file = Path(path) if path else ROOT / ".env"
    try:
        lines = env_file.read_text().splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Settings:
    api_key: str
    model: str
    fast_model: str  # planner and reply reading; can be a smaller model
    headless: bool
    max_steps: int
    runs_dir: str  # where run traces are written
    trace: bool  # OZYN_TRACE=0 turns tracing off
    resume_minutes: int  # an unfinished purchase this young is picked up again; 0 turns recovery off


def _minutes(value, default=15):
    """Whole minutes from the environment; anything that is not a number is the default, a negative is 0 (off)."""
    try:
        return max(0, int(str(value).strip())) if value is not None and str(value).strip() else default
    except ValueError:
        return default


def settings():
    model = os.environ.get("OZYN_MODEL") or DEFAULT_MODEL
    return Settings(
        api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
        model=model,
        fast_model=os.environ.get("OZYN_FAST_MODEL") or model,
        headless=os.environ.get("OZYN_HEADLESS", "").strip().lower() not in ("0", "false", "no"),
        max_steps=int(os.environ.get("OZYN_MAX_STEPS") or 50),
        runs_dir=os.environ.get("OZYN_RUNS_DIR") or "runs",
        trace=os.environ.get("OZYN_TRACE") != "0",
        resume_minutes=_minutes(os.environ.get("OZYN_RESUME_MINUTES")),
    )
