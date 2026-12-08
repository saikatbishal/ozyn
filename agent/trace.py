"""The run trace: one JSON line per event, in runs/<UTC time>-<task id>.jsonl.

It is how a failing run is debugged, and the source of the production numbers (tools/metrics.py).
One-time codes never reach it, and a trace that cannot be written turns itself off without touching the run.
"""

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from agent.config import settings

OUTCOME_CHARS = 300
CODE_RUN = re.compile(r"(?<!\d)\d{6}(?!\d)")  # any run of six digits could be a code
REDACTED = "[code removed]"


class Trace:
    def __init__(self, task_id, directory, enabled=True, clock=time.monotonic):
        self._clock = clock
        self._started = clock()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safe_id = re.sub(r"[^A-Za-z0-9._-]", "_", str(task_id))[:80] or "run"
        self._file = Path(directory) / f"{stamp}-{safe_id}.jsonl"
        self._on = bool(enabled)
        self._secrets = set()

    @classmethod
    def start(cls, task_id):
        """A trace set up from the settings. Never raises: a broken setup gives a trace that is off."""
        try:
            config = settings()
            return cls(task_id, config.runs_dir, enabled=config.trace)
        except Exception:
            return cls(task_id, ".", enabled=False)

    @property
    def path(self):
        """Where the trace is being written, or None when tracing is off."""
        return str(self._file) if self._on else None

    def secret(self, code):
        """Remembers a code the user gave, so that it is removed from everything logged afterwards."""
        code = str(code or "").strip()
        if len(code) >= 4:
            self._secrets.add(code)

    # Events ------------------------------------------------------------------------------------

    def brief(self, brief):
        self._write("brief", brief=brief)

    def step(self, tool, arguments, outcome, url):
        if not self._on:
            return
        try:  # called from a finally: it must never replace the exception that is already on its way
            self._write("step", tool=tool, arguments=arguments, outcome=self._clean(outcome)[:OUTCOME_CHARS], url=url)
        except Exception:
            self._on = False

    def approval(self, amount_inr, kind):
        self._write("approval", amount_inr=amount_inr, kind=kind)

    def result(self, result):
        self._write("result", result=result)

    # Writing -----------------------------------------------------------------------------------

    def _clean(self, value):
        """The value with every code taken out, however deep inside it is."""
        if isinstance(value, str):
            for code in self._secrets:
                value = value.replace(code, REDACTED)
            return CODE_RUN.sub(REDACTED, value)
        if isinstance(value, dict):
            return {self._clean(str(key)): self._clean(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._clean(item) for item in value]
        return value

    def _write(self, event, **fields):
        if not self._on:
            return
        try:
            line = {"t": round(self._clock() - self._started, 2), "event": event, **self._clean(fields)}
            self._file.parent.mkdir(parents=True, exist_ok=True)
            with self._file.open("a", encoding="utf-8") as out:
                out.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
        except (OSError, ValueError):
            self._on = False  # tracing never breaks a run
