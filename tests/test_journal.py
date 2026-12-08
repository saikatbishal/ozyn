"""The purchase journal: a durable record that never breaks a run."""

import json

import pytest

from agent.journal import Journal, Unfinished, key_for

PHONE, STORE, MESSAGE = "9000000001", "http://127.0.0.1:5098", "Order 1 L milk"


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def open_journal(tmp_path, clock=None, phone=PHONE, store=STORE, message=MESSAGE):
    return Journal.open(tmp_path, phone, store, message, now=clock or Clock())


def test_key_is_stable_under_case_and_spacing():
    assert key_for(PHONE, STORE, "Order 1 L milk") == key_for(PHONE, STORE, "  ORDER   1 l\tmilk \n")
    assert key_for(PHONE, STORE + "/", "x") == key_for(PHONE, STORE + "/cart?q=1", "x")  # the store's origin only


def test_key_differs_by_phone_store_and_message():
    base = key_for(PHONE, STORE, MESSAGE)
    assert len({base, key_for("9000000002", STORE, MESSAGE), key_for(PHONE, "http://127.0.0.1:5099", MESSAGE),
                key_for(PHONE, STORE, "Order 2 L milk")}) == 4


def test_events_round_trip(tmp_path):
    journal = open_journal(tmp_path)
    journal.started("t1")
    assert journal.unfinished() == Unfinished(None, False, None, False)
    journal.approved(93)
    assert journal.unfinished() == Unfinished(93, False, None, False)
    journal.pay_clicked(93)
    assert journal.unfinished() == Unfinished(93, True, None, False)
    journal.order_page(f"{STORE}/payment/abc", 93)
    assert journal.unfinished() == Unfinished(93, True, f"{STORE}/payment/abc", False)
    journal.qr_sent(93)
    assert journal.unfinished() == Unfinished(93, True, f"{STORE}/payment/abc", True)


def test_each_line_is_json_in_one_file_per_key(tmp_path):
    journal = open_journal(tmp_path)
    journal.started("t1")
    journal.approved(93)
    open_journal(tmp_path, message="something else").started("t2")
    files = sorted(tmp_path.glob("*.jsonl"))
    assert len(files) == 2
    mine = tmp_path / f"{key_for(PHONE, STORE, MESSAGE)}.jsonl"
    assert [json.loads(line)["event"] for line in mine.read_text().splitlines()] == ["started", "approved"]


def test_nothing_secret_is_written(tmp_path):
    journal = open_journal(tmp_path)
    journal.started("t1")
    journal.approved(93)
    text = "".join(path.read_text() for path in tmp_path.glob("*.jsonl"))
    assert set(json.loads(text.splitlines()[1])) == {"t", "event", "total"}
    assert "otp" not in text.lower() and MESSAGE not in text


def test_closed_ends_the_attempt(tmp_path):
    journal = open_journal(tmp_path)
    journal.started("t1")
    journal.approved(93)
    journal.close("paid")
    assert journal.unfinished() is None


def test_a_young_attempt_is_unfinished_and_an_old_one_is_not(tmp_path):
    clock = Clock()
    journal = open_journal(tmp_path, clock)
    journal.started("t1")
    clock.t += 14 * 60
    assert journal.unfinished() is not None
    clock.t += 60  # 15 minutes after its last event
    assert journal.unfinished() is None


def test_an_event_from_the_future_is_not_young(tmp_path):
    clock = Clock()
    journal = open_journal(tmp_path, clock)
    journal.started("t1")
    clock.t -= 60  # the clock now reads earlier than the last event
    assert journal.unfinished() is None


def test_the_limit_counts_from_the_last_event(tmp_path):
    clock = Clock()
    journal = open_journal(tmp_path, clock)
    journal.started("t1")
    clock.t += 10 * 60
    journal.approved(93)
    clock.t += 10 * 60
    assert journal.unfinished() is not None


def test_the_limit_comes_from_the_settings(tmp_path, monkeypatch):
    clock = Clock()
    journal = open_journal(tmp_path, clock)
    journal.started("t1")
    clock.t += 2 * 60
    monkeypatch.setenv("OZYN_RESUME_MINUTES", "1")
    assert journal.unfinished() is None
    monkeypatch.setenv("OZYN_RESUME_MINUTES", "3")
    assert journal.unfinished() is not None


@pytest.mark.parametrize("value", ["0", "-5"])
def test_recovery_can_be_turned_off(tmp_path, monkeypatch, value):
    journal = open_journal(tmp_path)
    journal.started("t1")
    journal.approved(93)
    monkeypatch.setenv("OZYN_RESUME_MINUTES", value)
    assert journal.unfinished() is None


def test_a_bad_setting_means_the_default(tmp_path, monkeypatch):
    journal = open_journal(tmp_path)
    journal.started("t1")
    monkeypatch.setenv("OZYN_RESUME_MINUTES", "soon")
    assert journal.unfinished() is not None


def test_a_missing_file_means_nothing_to_recover(tmp_path):
    assert open_journal(tmp_path / "nowhere").unfinished() is None


@pytest.mark.parametrize("content", ["not json\n", '{"t": 1, "event": "started"}\n{broken', "[1, 2]\n",
                                     '{"t": "x", "event": "started"}\n', b"\xff\xfe\n"])
def test_a_corrupt_file_means_no_recovery(tmp_path, content):
    open_journal(tmp_path).started("t0")
    data = content if isinstance(content, bytes) else content.encode()
    (tmp_path / f"{key_for(PHONE, STORE, MESSAGE)}.jsonl").write_bytes(data)
    assert open_journal(tmp_path).unfinished() is None


def test_another_request_has_its_own_attempts(tmp_path):
    journal = open_journal(tmp_path)
    journal.started("t1")
    journal.approved(93)
    for other in (open_journal(tmp_path, message="Order bread"), open_journal(tmp_path, phone="9000000002"),
                  open_journal(tmp_path, store="http://127.0.0.1:1")):
        assert other.unfinished() is None


def test_a_second_started_hides_the_first_attempt(tmp_path):
    journal = open_journal(tmp_path)
    journal.started("t1")
    journal.approved(93)
    journal.pay_clicked(93)
    journal.order_page(f"{STORE}/payment/abc", 93)
    journal.started("t2")
    assert journal.unfinished() == Unfinished(None, False, None, False)


def test_a_closed_first_attempt_does_not_close_the_second(tmp_path):
    journal = open_journal(tmp_path)
    journal.started("t1")
    journal.close("paid")
    assert journal.unfinished() is None
    journal.started("t2")
    journal.approved(93)
    assert journal.unfinished() == Unfinished(93, False, None, False)


def test_an_unwritable_directory_does_not_raise(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    journal = open_journal(blocker / "journal")
    journal.started("t1")
    journal.approved(93)
    journal.close("paid")
    assert journal.unfinished() is None


def test_a_journal_that_could_not_be_set_up_records_nothing():
    journal = Journal.open(None, PHONE, STORE, MESSAGE)
    journal.started("t1")
    assert journal.unfinished() is None

