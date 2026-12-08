"""Guards for failures A, B and C and for the starter chat's rules. No model and no browser needed.

If a prompt edit or a refactor brings an old failure back, one of these goes red.
"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.approval import APPROVED, DECLINED, NO_ANSWER, OVER_LIMIT, ApprovalDesk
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


# The starter chat's rules: once per distinct total, int amounts, None is never a yes.

def test_same_total_is_never_asked_twice_after_a_yes():
    chat = Chat(approvals=["yes"])
    desk = ApprovalDesk(chat, PaymentGate("after_approval"), classify=labels({"yes": Reading("approve")}))
    desk.seek(93, "Milk")
    assert desk.seek(93, "Milk") == APPROVED  # e.g. after a gateway error
    assert chat.approval_amounts == [93]


def test_a_changed_total_is_asked_again_and_the_old_yes_no_longer_pays():
    chat = Chat(approvals=["yes", "yes"])
    gate = PaymentGate("after_approval")
    desk = ApprovalDesk(chat, gate, classify=labels({"yes": Reading("approve")}))
    desk.seek(93, "Milk")
    assert desk.seek(103, "Milk") == APPROVED
    assert chat.approval_amounts == [93, 103]
    with pytest.raises(GateClosed):
        gate.check_pay(93)


def test_no_answer_stops_without_paying_or_asking_again():
    chat = Chat(approvals=[None])
    gate = PaymentGate("after_approval")
    assert ApprovalDesk(chat, gate, classify=labels({})).seek(93, "Milk") == NO_ANSWER
    assert chat.approval_amounts == [93]
    with pytest.raises(GateClosed):
        gate.check_pay(93)


def test_a_no_stops_without_paying():
    chat = Chat(approvals=["no"])
    gate = PaymentGate("after_approval")
    assert ApprovalDesk(chat, gate, classify=labels({"no": Reading("decline")})).seek(93, "Milk") == DECLINED
    with pytest.raises(GateClosed):
        gate.check_pay(93)


def test_a_question_is_answered_through_ask_and_the_next_reply_decides():
    chat = Chat(approvals=["delivery?"], questions=["ok buy"])
    gate = PaymentGate("after_approval")
    desk = ApprovalDesk(chat, gate,
                        classify=labels({"delivery?": Reading("question", question="delivery?"),
                                         "ok buy": Reading("approve")}),
                        answer=lambda q, page, amount: "Yes, delivery of ₹25 is included.")
    assert desk.seek(93, "Milk") == APPROVED
    assert chat.approval_amounts == [93]
    assert "25" in chat.asked[0]


def test_a_price_condition_that_is_not_met_does_not_pay():
    chat = Chat(approvals=["only under 90"])
    gate = PaymentGate("after_approval")
    desk = ApprovalDesk(chat, gate, classify=labels({"only under 90": Reading("conditional", max_total_inr=90)}))
    assert desk.seek(93, "Milk") == OVER_LIMIT
    assert "90" in chat.said[-1]
    with pytest.raises(GateClosed):
        gate.check_pay(93)


def test_a_price_condition_that_is_met_pays():
    gate = PaymentGate("after_approval")
    desk = ApprovalDesk(Chat(approvals=["under 100"]), gate,
                        classify=labels({"under 100": Reading("conditional", max_total_inr=100)}))
    assert desk.seek(93, "Milk") == APPROVED


def test_an_unclear_reply_gets_one_more_approval_request_at_most():
    chat = Chat(approvals=["hmm", "hmm"], questions=["hmm"] * 5)
    ApprovalDesk(chat, PaymentGate("after_approval"), classify=labels({})).seek(93, "Milk")
    assert chat.approval_amounts == [93, 93]


# The agent sees the shop only through the browser.

def test_agent_code_never_touches_the_shop_data_or_mock_endpoints():
    for path in (ROOT / "agent").glob("*.py"):
        source = path.read_text()
        assert "mock_client" not in source, path
        assert "shop.app" not in source and "from shop" not in source, path
        assert not re.search(r"requests\.(get|post)\([^)]*(shop|mock)", source), path
