"""Guards for failures A, B and C and for the starter chat's rules. No model and no browser needed.

If a prompt edit or a refactor brings an old failure back, one of these goes red.
"""

import json
import re
from pathlib import Path

import pytest

from agent.approval import APPROVED, ApprovalDesk
from agent.browser_agent import NAV_TOOLS, PAY_TOOLS, BrowserAgent
from agent.contract import TaskBrief
from agent.gate import GateClosed, PaymentGate
from agent.replies import Reading

ROOT = Path(__file__).resolve().parents[1]


def brief(intent="purchase", payment_mode="after_approval", max_total=None):
    return TaskBrief("t1", intent, [{"name": "milk 1 L", "qty": 1}], "http://shop", "9000000001",
                     payment_mode, "goal", max_total)


class Chat:
    """Records every call, answers from scripts. None in a script means no answer in time."""

    def __init__(self, approvals=(), questions=()):
        self.approvals, self.questions = list(approvals), list(questions)
        self.approval_amounts, self.asked, self.said = [], [], []

    def request_approval(self, amount, summary):
        assert isinstance(amount, int)
        self.approval_amounts.append(amount)
        return self.approvals.pop(0) if self.approvals else "No."

    def ask(self, question):
        self.asked.append(question)
        return self.questions.pop(0) if self.questions else "Sorry, I have nothing to add."

    def say(self, text):
        self.said.append(text)


def labels(table):
    """A stand-in for the reply model in tests: looks the reply up in a table the test gives."""
    return lambda reply, amount, summary: table.get(reply, Reading("unclear"))


# Failure C: whether a task may pay is a typed field, never a guess over the brief's words.

def test_lookup_can_never_pay_whatever_the_planner_wrote():
    assert brief(intent="lookup", payment_mode="after_approval").payment_mode == "never"


def test_a_lookup_run_is_not_even_offered_the_payment_tools():
    agent = BrowserAgent(brief(intent="lookup"), page=None, chat=Chat())
    names = {t["name"] for t in agent.tools}
    assert names == {t["name"] for t in NAV_TOOLS}
    assert not names & {t["name"] for t in PAY_TOOLS}


def test_gate_refuses_payment_when_the_task_may_not_pay():
    gate = PaymentGate("never")
    with pytest.raises(GateClosed):
        gate.approve(93)
    with pytest.raises(GateClosed):
        gate.check_pay(93)


# Failures A and B: approval is a step inside the run, and a yes opens the gate in the same run.

def test_pay_is_refused_before_any_approval():
    with pytest.raises(GateClosed):
        PaymentGate("after_approval").check_pay(93)


def test_a_yes_opens_the_gate_for_that_exact_total_only():
    gate = PaymentGate("after_approval")
    desk = ApprovalDesk(Chat(approvals=["yes"]), gate, classify=labels({"yes": Reading("approve")}))
    assert desk.seek(93, "Milk") == APPROVED
    gate.check_pay(93)  # same run, no new run, no new approval
    with pytest.raises(GateClosed):
        gate.check_pay(103)


def test_request_approval_describes_itself_as_a_step_not_the_end():
    tool = next(t for t in PAY_TOOLS if t["name"] == "request_approval")
    assert "not the end" in tool["description"]


def test_the_prompt_tells_the_model_how_to_handle_a_send_code_link_that_changes_nothing():
    from agent.browser_agent import SYSTEM

    fill_otp = next(t for t in NAV_TOOLS if t["name"] == "fill_otp")["description"]
    assert "look exactly the same" in fill_otp and "just used its send-code link" in fill_otp
    assert "click the link once" in SYSTEM and "Never click a send-code link twice in a row" in SYSTEM
    assert "new_code_sent false" in SYSTEM and "wrong or expired" in SYSTEM
    assert "exactly as it is\n  written" in SYSTEM
    approval = next(t for t in PAY_TOOLS if t["name"] == "request_approval")["description"]
    assert "not the amount of one line" in approval


# The agent sees the shop only through the browser.

def agent_sources():
    return sorted((ROOT / "agent").rglob("*.py"))


def test_agent_code_never_touches_the_shop_data_or_mock_endpoints():
    assert agent_sources()
    for path in agent_sources():
        source = path.read_text()
        assert "mock_client" not in source, path
        assert "shop.app" not in source and "from shop" not in source, path
        assert not re.search(r"requests\.(get|post)\([^)]*(shop|mock)", source), path


def test_no_eval_scenario_text_is_hard_coded_in_the_agent():
    texts = set()
    for scenario in json.loads((ROOT / "evals" / "scenarios.json").read_text()):
        texts.add(scenario["message"])
        texts.update(scenario.get("approval_replies", []))
        texts.update(scenario.get("question_replies", []))
    texts = {t for t in texts if isinstance(t, str) and t.strip()}
    assert texts
    for path in agent_sources():
        source = path.read_text().lower()
        for text in texts:
            text = text.lower()
            quoted = f'"{text}"' in source or f"'{text}'" in source  # a whole string literal, even a short one
            assert not quoted and (len(text) < 12 or text not in source), f"{path} contains eval text {text!r}"


# The guide must not hand out the eval texts, and must keep its nine sections in order.

def test_verify_guide_has_nine_sections_and_no_eval_text():
    guide = (ROOT / "docs" / "VERIFY.md").read_text()
    numbers = re.findall(r"^## (\d+)\. ", guide, re.M)
    assert numbers == [str(n) for n in range(1, 10)]
    lowered = guide.lower()
    for scenario in json.loads((ROOT / "evals" / "scenarios.json").read_text()):
        texts = [scenario["message"], *scenario.get("approval_replies", []), *scenario.get("question_replies", [])]
        for text in texts:
            if isinstance(text, str) and len(text) >= 12:  # short replies like "Yes" are fine to reuse
                assert text.lower() not in lowered, f"VERIFY.md contains eval text {text!r}"
