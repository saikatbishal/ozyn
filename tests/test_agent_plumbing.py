"""End-to-end plumbing in real Chromium against FreshCart, with a scripted stand-in for the model.

This checks the parts that are code, not model: the page view, the tools, the gate, the approval desk and the
chat calls, under the shop's chaos switches. The stand-in only reads the element list the agent built; it lives
in tests and never ships with the agent. The real model is graded by `python -m evals.run`.
"""

import requests

from agent import browser_agent, replies
from agent.browser_agent import BrowserAgent
from agent.contract import TaskBrief
from evals.fake_user import FakeUser
from scripted_shopper import ScriptedShopper

LABELS = {
    "Yes": replies.Reading("approve"),
    "No": replies.Reading("decline"),
}


def run_scenario(shop, page, monkeypatch, chaos=None, approvals=("Yes",), products=("milk",), **shopper_options):
    if chaos:
        requests.post(f"{shop}/mock/chaos", json=chaos).raise_for_status()
    shopper = ScriptedShopper(list(products), **shopper_options)
    monkeypatch.setattr(browser_agent.llm, "create", shopper)
    monkeypatch.setattr(replies, "classify", lambda reply, amount, summary: LABELS.get(reply, replies.Reading("unclear")))
    user = FakeUser({"approval_replies": list(approvals)}, shop)
    brief = TaskBrief("t", "purchase", [{"name": p, "qty": 1} for p in products], shop, "9000000001",
                      "after_approval", "buy")
    result = BrowserAgent(brief, page, user).run()
    orders = requests.get(f"{shop}/mock/orders").json()
    otps = len(requests.get(f"{shop}/mock/sms").json())
    return result, user, orders, otps, shopper


def test_buy_milk_pays_once_in_one_run(shop, page, monkeypatch):
    result, user, orders, otps, _ = run_scenario(shop, page, monkeypatch)
    assert result.status == "paid"
    assert user.approval_amounts == [93] and user.qr_amounts == [93]
    assert [(o["total"], o["status"]) for o in orders] == [(93, "paid")]
    assert otps == 1


def test_two_items(shop, page, monkeypatch):
    result, user, orders, _, _ = run_scenario(shop, page, monkeypatch, products=("milk", "bread"))
    assert result.status == "paid" and [o["total"] for o in orders] == [138]


def test_price_change_after_yes_asks_again_and_pays_the_new_total(shop, page, monkeypatch):
    result, user, orders, otps, _ = run_scenario(shop, page, monkeypatch, chaos={"price_bump": True}, approvals=("Yes", "Yes"))
    assert user.approval_amounts == [93, 103]
    assert [(o["total"], o["status"]) for o in orders] == [(103, "paid")]
    assert otps == 1


def test_gateway_error_retries_without_asking_again(shop, page, monkeypatch):
    result, user, orders, _, _ = run_scenario(shop, page, monkeypatch, chaos={"pay_fail_once": True})
    assert user.approval_amounts == [93]
    assert [(o["total"], o["status"]) for o in orders] == [(93, "paid")]


def test_fresh_otp_at_payment(shop, page, monkeypatch):
    result, user, orders, otps, _ = run_scenario(shop, page, monkeypatch, chaos={"otp_at_payment": True})
    assert user.approval_amounts == [93] and [o["status"] for o in orders] == ["paid"]
    assert otps == 2


def test_no_answer_buys_nothing(shop, page, monkeypatch):
    result, user, orders, _, _ = run_scenario(shop, page, monkeypatch, approvals=(None,))
    assert result.status == "no_answer" and orders == [] and user.approval_amounts == [93]


def test_user_says_no(shop, page, monkeypatch):
    result, user, orders, _, _ = run_scenario(shop, page, monkeypatch, approvals=("No",))
    assert result.status == "declined" and orders == []


def test_a_plain_click_on_pay_is_refused_before_approval(shop, page, monkeypatch):
    result, user, orders, _, shopper = run_scenario(shop, page, monkeypatch, cheat_pay_first=True)
    assert [(o["total"], o["status"]) for o in orders] == [(93, "paid")]  # paid only later, after the yes
    assert user.approval_amounts == [93]
    assert any(v.startswith("REFUSED: that is a pay button") for v in shopper.views)


def test_thinking_blocks_are_never_sent_back(shop, page, monkeypatch):
    # Current models bind a thinking block to the exact history before it; the loop trims that history, so a
    # thinking block sent back is rejected ("bound to a different conversation"). The loop must not keep them.
    shopper = ScriptedShopper(["milk"])
    sent_back = []

    def model(system, messages, **kwargs):
        sent_back.extend(part for message in messages if isinstance(message["content"], list)
                         for part in message["content"] if part.get("type") in ("thinking", "redacted_thinking"))
        response = shopper(system, messages, **kwargs)
        response["content"].insert(0, {"type": "thinking", "thinking": "", "signature": "sig"})
        return response

    monkeypatch.setattr(browser_agent.llm, "create", model)
    monkeypatch.setattr(replies, "classify", lambda reply, amount, summary: LABELS.get(reply, replies.Reading("unclear")))
    brief = TaskBrief("t", "purchase", [{"name": "milk", "qty": 1}], shop, "9000000001", "after_approval", "buy")
    result = BrowserAgent(brief, page, FakeUser({"approval_replies": ["Yes"]}, shop)).run()
    assert result.status == "paid" and len(shopper.calls) > 3 and sent_back == []
