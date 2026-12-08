"""The run trace: events in order, no codes, switched off or broken without breaking the run."""

import json
import re

import pytest

from agent import browser_agent, main, replies
from agent.contract import TaskBrief
from agent.trace import Trace
from evals.fake_user import FakeUser
from scripted_shopper import ScriptedShopper


class RecordingUser(FakeUser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.codes = []

    def request_otp(self, phone):
        code = super().request_otp(phone)
        self.codes.append(code)
        return code


def purchase(shop, monkeypatch, create=None, replies_=("Yes",)):
    brief = TaskBrief("t1", "purchase", [{"name": "milk", "qty": 1}], shop, "9000000001", "after_approval", "buy")
    monkeypatch.setenv("OZYN_HEADLESS", "1")
    monkeypatch.setattr(replies, "classify", lambda r, a, s: replies.Reading("approve") if r == "Yes" else replies.Reading("unclear"))
    monkeypatch.setattr(main, "plan", lambda message, profile, shop_url: brief)
    monkeypatch.setattr(browser_agent.llm, "create", create or ScriptedShopper(["milk"]))
    user = RecordingUser({"approval_replies": list(replies_)}, shop)
    return main.run("Order 1 L milk", user, shop), user


def trace_files(tmp_path):
    return sorted((tmp_path / "runs").glob("*.jsonl"))


def test_a_purchase_leaves_a_trace_without_any_code(shop, monkeypatch, tmp_path):
    result, user = purchase(shop, monkeypatch)
    assert result.status == "paid"
    (file,) = trace_files(tmp_path)
    assert file.name.endswith("-t1.jsonl")
    text = file.read_text()
    events = [json.loads(line) for line in text.splitlines()]  # every line is valid JSON
    names = [e["event"] for e in events]
    assert names[0] == "brief" and names[-1] == "result" and names.count("brief") == names.count("result") == 1
    assert set(names) == {"brief", "step", "approval", "result"}
    assert all(isinstance(e["t"], (int, float)) and e["t"] == round(e["t"], 2) for e in events)
    assert [e["t"] for e in events] == sorted(e["t"] for e in events)
    assert events[0]["brief"]["task_id"] == "t1"
    approval = next(e for e in events if e["event"] == "approval")
    assert approval == {"t": approval["t"], "event": "approval", "amount_inr": 93, "kind": "approve"}
    assert names.index("approval") < names.index("result")
    steps = [e for e in events if e["event"] == "step"]
    assert steps[0]["tool"] == "goto" and steps[-1]["tool"] == "send_payment_qr"
    assert all(set(s) == {"t", "event", "tool", "arguments", "outcome", "url"} and len(s["outcome"]) <= 300 for s in steps)
    assert events[-1]["result"]["status"] == "paid" and events[-1]["result"]["total_inr"] == 93
    assert "trace:" not in (result.note or "")  # the path is only given for a failed run
    assert user.codes and all(re.fullmatch(r"\d{6}", c) for c in user.codes)
    for code in user.codes:
        assert code not in text
    assert any(s["tool"] == "fill_otp" for s in steps)


def test_the_user_reply_to_an_otp_request_is_never_logged(tmp_path):
    trace = Trace("x", tmp_path)
    trace.secret("a1b2c3d4")
    trace.step("fill", {"ref": 3, "text": "123456"}, "typed 654321 and a1b2c3d4 and 98765432", "http://x/?c=777777")
    trace.result({"approvals": [{"reply": "my code is 111222", "kind": "unclear"}]})
    text = next(tmp_path.glob("*.jsonl")).read_text()
    for secret in ("123456", "654321", "a1b2c3d4", "777777", "111222"):
        assert secret not in text
    assert "98765432" in text  # only six-digit runs and the remembered code go


def test_the_outcome_is_cut_to_300_characters(tmp_path):
    trace = Trace("x", tmp_path)
    trace.step("click", {}, "y" * 500, None)
    assert len(json.loads(next(tmp_path.glob("*.jsonl")).read_text())["outcome"]) == 300


def test_trace_off_writes_nothing(shop, monkeypatch, tmp_path):
    monkeypatch.setenv("OZYN_TRACE", "0")
    result, _ = purchase(shop, monkeypatch)
    assert result.status == "paid" and not list((tmp_path / "runs").glob("*.jsonl"))  # the journal is not a trace


def test_an_unwritable_directory_does_not_break_the_run(shop, monkeypatch, tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x")
    monkeypatch.setenv("OZYN_RUNS_DIR", str(blocker / "runs"))
    result, _ = purchase(shop, monkeypatch)
    assert result.status == "paid"


def test_a_failed_run_says_where_its_trace_is(shop, monkeypatch, tmp_path):
    def create(*args, **kwargs):
        raise RuntimeError("model went sideways")

    result, _ = purchase(shop, monkeypatch, create=create)
    (file,) = trace_files(tmp_path)
    assert result.status == "failed" and "RuntimeError: model went sideways" in result.note
    assert f"trace: {file}" in result.note
    assert json.loads(file.read_text().splitlines()[-1])["result"]["status"] == "failed"


def test_a_failed_run_with_tracing_off_gives_no_path(shop, monkeypatch):
    monkeypatch.setenv("OZYN_TRACE", "0")

    def create(*args, **kwargs):
        raise RuntimeError("boom")

    result, _ = purchase(shop, monkeypatch, create=create)
    assert result.status == "failed" and "trace:" not in result.note


def test_a_failing_plan_is_traced_too(shop, monkeypatch, tmp_path):
    def broken(message, profile, shop_url):
        raise RuntimeError("no plan")

    monkeypatch.setattr(main, "plan", broken)
    result = main.run("hi", FakeUser({}, shop), shop)
    assert result.status == "failed" and "trace:" in result.note
    (file,) = trace_files(tmp_path)
    assert file.name.endswith("-none.jsonl")


def test_settings_defaults(monkeypatch):
    from agent.config import settings

    monkeypatch.delenv("OZYN_RUNS_DIR")
    monkeypatch.delenv("OZYN_TRACE", raising=False)
    assert settings().runs_dir == "runs" and settings().trace is True
    monkeypatch.setenv("OZYN_TRACE", "0")
    assert settings().trace is False


def test_a_task_id_cannot_escape_the_directory(tmp_path):
    trace = Trace("../../evil", tmp_path)
    trace.approval(1, "approve")
    (file,) = tmp_path.glob("*.jsonl")
    assert file.parent == tmp_path and "/" not in file.name


def test_a_trace_that_loses_its_file_turns_itself_off(tmp_path):
    trace = Trace("x", tmp_path / "gone")
    (tmp_path / "gone").write_text("in the way")
    trace.approval(1, "approve")
    assert trace.path is None
    trace.approval(2, "approve")  # still silent


def test_step_never_raises_even_with_a_bad_outcome_or_when_off(tmp_path):
    Trace("x", tmp_path).step("click", {}, None, None)  # not a string: still silent
    off = Trace("x", tmp_path, enabled=False)
    off.step("click", {}, None, None)
    assert off.path is None
