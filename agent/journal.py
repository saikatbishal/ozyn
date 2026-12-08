"""The purchase journal: a small durable record of how far a purchase run got.

A run can be killed after the user said yes. The retry is a new process with a fresh browser: no cart, no
sign-in, no memory. The journal is what it can read to know that an earlier attempt for the same request
stopped halfway, and where, so that it never places a second order and never pays on an earlier yes.

One JSON-lines file per request key, under `<runs dir>/journal/`. Each line is flushed and fsynced. A run that
is killed writes no `closed` line: that is the crash signal. Writing or reading never breaks a run, like the
trace: any OSError or bad line is swallowed, and a journal that cannot be read means no recovery.
One-time codes and the user's replies are never written; only totals, the order page address and statuses are.
"""

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from agent.config import settings


def key_for(phone, store_url, message):
    """The idempotency key of a request: the same person, store and words (case and spacing aside) give the same key.
    It says nothing about what the user wants; it only recognizes a repeated request."""
    parts = urlparse(str(store_url))
    origin = f"{parts.scheme}://{parts.netloc}".lower()
    words = " ".join(str(message).casefold().split())
    text = "\0".join([str(phone).strip(), origin, words])
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Unfinished:
    approved_total: Optional[int]  # the total of the order if there is one, else the last total the user approved
    pay_clicked: bool  # the pay button was pressed: an order may exist
    order_url: Optional[str]  # the order's payment page, if the run got that far
    qr_sent: bool  # the payment QR had already gone to the user


class Journal:
    def __init__(self, directory, key, now=time.time):
        self._file = Path(directory) / f"{key}.jsonl" if directory is not None and key else None
        self._now = now

    @classmethod
    def open(cls, directory, phone, store_url, message, now=time.time):
        """The journal for this request. Never raises: a setup that fails gives a journal that records nothing."""
        try:
            return cls(directory, key_for(phone, store_url, message), now)
        except Exception:
            return cls(None, None, now)

    # Events ------------------------------------------------------------------------------------

    def started(self, task_id):
        self._write("started", task_id=task_id)

    def approved(self, total):
        self._write("approved", total=int(total))

    def pay_clicked(self, total):
        self._write("pay_clicked", total=total if total is None else int(total))

    def order_page(self, url, total):
        self._write("order_page", url=str(url), total=int(total))

    def qr_sent(self, total):
        self._write("qr_sent", total=int(total))

    def close(self, status):
        self._write("closed", status=str(status))

    def _write(self, event, **fields):
        if self._file is None:
            return
        try:
            line = json.dumps({"t": self._now(), "event": event, **fields}, ensure_ascii=False)
            self._file.parent.mkdir(parents=True, exist_ok=True)
            with self._file.open("a", encoding="utf-8") as out:
                out.write(line + "\n")
                out.flush()
                os.fsync(out.fileno())
        except (OSError, ValueError, TypeError):
            pass  # the journal never breaks a run

    # Reading -----------------------------------------------------------------------------------

    def unfinished(self):
        """What the newest attempt for this request got to, if it never closed and is still recent; else None."""
        try:
            window = settings().resume_minutes * 60
            if window <= 0 or self._file is None:
                return None
            events = []
            for line in self._file.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                event = json.loads(line)
                if not isinstance(event, dict) or not isinstance(event.get("event"), str):
                    return None
                events.append(event)
            starts = [i for i, event in enumerate(events) if event["event"] == "started"]
            if not starts:
                return None
            attempt = events[starts[-1]:]
            if any(event["event"] == "closed" for event in attempt):
                return None
            age = self._now() - float(attempt[-1]["t"])
            if age < 0 or age >= window:  # too old, or from a clock that is ahead of ours: not known to be young
                return None
            return _state(attempt)
        except Exception:  # unreadable, corrupt or odd: no recovery
            return None


def _state(attempt):
    approved = order_total = order_url = None
    pay_clicked = qr_sent = False
    for event in attempt:
        kind = event["event"]
        if kind == "approved":
            approved = int(event["total"])
        elif kind == "pay_clicked":
            pay_clicked = True
        elif kind == "order_page":
            order_url, order_total = str(event["url"]), int(event["total"])
        elif kind == "qr_sent":
            qr_sent = True
    return Unfinished(order_total if order_url else approved, pay_clicked, order_url, qr_sent)
