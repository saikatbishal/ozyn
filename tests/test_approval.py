import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent import llm, replies
from agent.approval import APPROVED, DECLINED, MAX_ROUNDS, NO_ANSWER, OVER_LIMIT, ApprovalDesk
from agent.contract import ApprovalRecord
from agent.gate import GateClosed, PaymentGate
from agent.replies import Reading


class Chat:
    """Records every call, answers from scripts. None in a script means no answer in time."""

    def __init__(self, approvals=(), questions=()):
        self.approvals, self.questions = list(approvals), list(questions)
        self.approval_amounts, self.asked, self.said = [], [], []

    def request_approval(self, amount, summary):
        assert type(amount) is int
        self.approval_amounts.append(amount)
        return self.approvals.pop(0) if self.approvals else "No."

    def ask(self, question):
        self.asked.append(question)
        return self.questions.pop(0) if self.questions else "Sorry, I have nothing to add."

    def say(self, text):
        self.said.append(text)


def labels(table):
    return lambda reply, amount, summary: table.get(reply, Reading("unclear"))


def desk(chat, table=None, max_total=None, answer=None):
    gate = PaymentGate("after_approval")
    return ApprovalDesk(chat, gate, max_total, classify=labels(table or {}), answer=answer), gate


def paid(gate, total):
    try:
        gate.check_pay(total)
    except GateClosed:
        return False
    return True


YES, NO = Reading("approve"), Reading("decline")


def test_approve_opens_the_gate():
    chat = Chat(approvals=["yes"])
    d, gate = desk(chat, {"yes": YES})
    assert d.seek(93, "Milk") == APPROVED
    assert paid(gate, 93) and not paid(gate, 94)
    assert chat.approval_amounts == [93]


def test_decline_does_not_pay():
    d, gate = desk(Chat(approvals=["no"]), {"no": NO})
    assert d.seek(93, "Milk") == DECLINED
    assert not paid(gate, 93)


def test_no_answer_is_never_a_yes():
    chat = Chat(approvals=[None])
    d, gate = desk(chat)
    assert d.seek(93, "Milk") == NO_ANSWER
    assert not paid(gate, 93)
    assert chat.approval_amounts == [93] and chat.asked == []


def test_total_over_the_brief_limit_asks_nothing():
    chat = Chat()
    d, gate = desk(chat, max_total=90)
    assert d.seek(93, "Milk") == OVER_LIMIT
    assert chat.approval_amounts == [] and chat.asked == []
    assert "90" in chat.said[-1] and "93" in chat.said[-1]
    assert not paid(gate, 93)


def test_total_equal_to_the_brief_limit_is_asked():
    chat = Chat(approvals=["yes"])
    d, _ = desk(chat, {"yes": YES}, max_total=93)
    assert d.seek(93, "Milk") == APPROVED


def test_conditional_met_pays_including_the_limit_itself():
    for limit in (100, 93):
        d, gate = desk(Chat(approvals=["c"]), {"c": Reading("conditional", max_total_inr=limit)})
        assert d.seek(93, "Milk") == APPROVED
        assert paid(gate, 93)


def test_conditional_not_met_does_not_pay():
    chat = Chat(approvals=["c"])
    d, gate = desk(chat, {"c": Reading("conditional", max_total_inr=90)})
    assert d.seek(93, "Milk") == OVER_LIMIT
    assert "90" in chat.said[-1]
    assert not paid(gate, 93)


def test_conditional_without_a_number_asks_through_ask():
    chat = Chat(approvals=["c"], questions=["y"])
    d, gate = desk(chat, {"c": Reading("conditional"), "y": YES})
    assert d.seek(93, "Milk") == APPROVED
    assert chat.approval_amounts == [93]
    assert len(chat.asked) == 1 and "93" in chat.asked[0]


def test_question_then_yes():
    chat = Chat(approvals=["d?"], questions=["ok"])
    d, gate = desk(chat, {"d?": Reading("question", question="delivery?"), "ok": YES},
                   answer=lambda q, page, amount: f"{q} Yes, ₹25 on page {page}.")
    assert d.seek(93, "Milk", "PAGE") == APPROVED
    assert chat.approval_amounts == [93]
    assert "delivery?" in chat.asked[0] and "PAGE" in chat.asked[0] and "₹93" in chat.asked[0]
    assert paid(gate, 93)


def test_question_then_no():
    d, gate = desk(Chat(approvals=["d?"], questions=["no"]),
                   {"d?": Reading("question", question="q"), "no": NO}, answer=lambda *a: "A.")
    assert d.seek(93, "Milk") == DECLINED
    assert not paid(gate, 93)


def test_question_then_no_answer_from_ask():
    chat = Chat(approvals=["d?"], questions=[None])
    d, gate = desk(chat, {"d?": Reading("question", question="q")}, answer=lambda *a: "A.")
    assert d.seek(93, "Milk") == NO_ANSWER
    assert not paid(gate, 93)
    assert chat.approval_amounts == [93]


def test_question_falls_back_to_the_reply_text_when_no_question_was_extracted():
    seen = []
    d, _ = desk(Chat(approvals=["what about delivery"], questions=[None]),
                {"what about delivery": Reading("question")},
                answer=lambda q, page, amount: seen.append(q) or "A.")
    d.seek(93, "Milk")
    assert seen == ["what about delivery"]


def test_change_request_is_not_done_and_asks_again():
    chat = Chat(approvals=["swap"], questions=["leave it"])
    d, gate = desk(chat, {"swap": Reading("change", change="oat milk"), "leave it": NO})
    assert d.seek(93, "Milk") == DECLINED
    assert "oat milk" in chat.asked[0] and "93" in chat.asked[0]
    assert chat.approval_amounts == [93]
    assert not paid(gate, 93)


def test_approve_with_a_change_note_pays_and_says_the_qr_line():
    chat = Chat(approvals=["go, other card"])
    d, gate = desk(chat, {"go, other card": Reading("approve", change="use my other card")})
    assert d.seek(93, "Milk") == APPROVED
    assert "UPI QR" in chat.said[-1]
    assert paid(gate, 93)


def test_unclear_twice_makes_exactly_two_requests_then_asks():
    chat = Chat(approvals=["hmm", "hmm"], questions=["yes"])
    d, gate = desk(chat, {"yes": YES})
    assert d.seek(93, "Milk") == APPROVED
    assert chat.approval_amounts == [93, 93]
    assert len(chat.asked) == 1
    assert paid(gate, 93)


def test_still_unclear_after_max_rounds_is_declined():
    chat = Chat(approvals=["hmm", "hmm"], questions=["hmm"] * 10)
    d, gate = desk(chat)
    assert d.seek(93, "Milk") == DECLINED
    assert chat.approval_amounts == [93, 93]
    assert len(chat.asked) == MAX_ROUNDS - 2  # the last reply is read, and nothing is asked after it
    assert len(d.records) == MAX_ROUNDS and all(r.kind == "unclear" for r in d.records)
    assert "haven't paid" in chat.said[-1]
    assert not paid(gate, 93)
    assert gate.approved_total is None


def test_same_total_after_a_yes_asks_nothing_new():
    chat = Chat(approvals=["yes"])
    d, gate = desk(chat, {"yes": YES})
    d.seek(93, "Milk")
    records = len(d.records)
    assert d.seek(93, "Milk") == APPROVED
    assert chat.approval_amounts == [93] and chat.asked == []
    assert len(d.records) == records
    assert paid(gate, 93)


def test_same_total_after_a_no_asks_nothing_new():
    chat = Chat(approvals=["no"])
    d, _ = desk(chat, {"no": NO})
    d.seek(93, "Milk")
    assert d.seek(93, "Milk") == DECLINED
    assert chat.approval_amounts == [93] and chat.asked == []


def test_a_new_total_after_a_yes_asks_again_and_the_old_total_cannot_pay():
    chat = Chat(approvals=["yes", "yes"])
    d, gate = desk(chat, {"yes": YES})
    d.seek(93, "Milk")
    assert d.seek(103, "Milk") == APPROVED
    assert chat.approval_amounts == [93, 103]
    assert paid(gate, 103) and not paid(gate, 93)


def test_records_hold_one_entry_per_reply_read():
    chat = Chat(approvals=["d?"], questions=["ok"])
    d, _ = desk(chat, {"d?": Reading("question", question="q"), "ok": YES}, answer=lambda *a: "A.")
    d.seek(93, "Milk")
    assert d.records == [ApprovalRecord(93, "d?", "question"), ApprovalRecord(93, "ok", "approve")]


def test_a_no_answer_is_recorded_with_no_reply():
    d, _ = desk(Chat(approvals=[None]))
    d.seek(93, "Milk")
    assert d.records == [ApprovalRecord(93, None, "no_answer")]


def test_amount_is_an_int_even_when_given_a_float_or_string():
    chat = Chat(approvals=["yes"])
    d, _ = desk(chat, {"yes": YES})
    d.seek("93", "Milk")
    assert chat.approval_amounts == [93]


def test_unreadable_reply_is_declined_and_nothing_is_paid():
    def broken(reply, amount, summary):
        raise llm.LLMError("down")

    chat = Chat(approvals=["yes"])
    gate = PaymentGate("after_approval")
    d = ApprovalDesk(chat, gate, classify=broken)
    assert d.seek(93, "Milk") == DECLINED
    assert "couldn't read" in chat.said[-1] and "haven't paid" in chat.said[-1]
    assert d.records == [ApprovalRecord(93, "yes", "unclear")]
    assert not paid(gate, 93)
    assert chat.approval_amounts == [93] and chat.asked == []


def test_the_desk_uses_replies_classify_at_call_time(monkeypatch):
    chat = Chat(approvals=["yes"])
    d = ApprovalDesk(chat, PaymentGate("after_approval"))
    monkeypatch.setattr(replies, "classify", lambda reply, amount, summary: YES)
    assert d.seek(93, "Milk") == APPROVED


def test_no_question_goes_out_after_the_last_round_whatever_the_reply_kind():
    for kind in (Reading("question", question="q"), Reading("change", change="oat"), Reading("conditional")):
        chat = Chat(approvals=["hmm", "hmm"], questions=["hmm", "x"])
        d, gate = desk(chat, {"x": kind}, answer=lambda *a: "A.")
        assert d.seek(93, "Milk") == DECLINED
        assert len(chat.asked) == 2 and chat.questions == []  # the last reply was read, and nothing asked after it
        assert not paid(gate, 93)


def test_a_yes_to_another_total_is_revoked_by_asking_about_a_new_one():
    for new_reply, table in (("no", {"no": NO}), (None, {}), ("hmm", {})):
        chat = Chat(approvals=["yes", new_reply, new_reply], questions=[None])
        d, gate = desk(chat, {"yes": YES, **table})
        d.seek(93, "Milk")
        assert paid(gate, 93)
        d.seek(103, "Milk")
        assert chat.approval_amounts[:2] == [93, 103]
        assert not paid(gate, 93) and not paid(gate, 103)


def test_asking_about_a_new_total_over_the_limit_also_revokes_the_old_yes():
    chat = Chat(approvals=["yes"])
    d, gate = desk(chat, {"yes": YES}, max_total=100)
    d.seek(93, "Milk")
    assert d.seek(103, "Milk") == OVER_LIMIT
    assert not paid(gate, 93)


def test_going_back_to_an_approved_total_restores_its_approval():
    chat = Chat(approvals=["yes", "no"])
    d, gate = desk(chat, {"yes": YES, "no": NO})
    d.seek(93, "Milk")
    d.seek(103, "Milk")
    assert not paid(gate, 93)
    assert d.seek(93, "Milk") == APPROVED
    assert chat.approval_amounts == [93, 103] and paid(gate, 93)


def test_a_failing_answer_model_gives_a_fixed_sentence_and_carries_on_asking():
    def broken(question, page, amount):
        raise llm.LLMError("down")

    chat = Chat(approvals=["d?"], questions=["yes"])
    d, gate = desk(chat, {"d?": Reading("question", question="delivery?"), "yes": YES}, answer=broken)
    assert d.seek(93, "Milk") == APPROVED
    assert "₹93" in chat.asked[0] and "can't look that up" in chat.asked[0]
    assert "Shall I go ahead and pay ₹93?" in chat.asked[0]
    assert paid(gate, 93)
