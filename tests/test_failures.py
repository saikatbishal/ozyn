"""The run survives the shop's chaos switches, alone and together: real Chromium, the scripted stand-in for the model.

Each test checks what really happened at the shop (orders, totals, codes sent) and what the user was asked.
"""

import re
import time

import requests

from agent import browser_agent, replies
from agent.browser_agent import BrowserAgent
from agent.contract import TaskBrief
from agent.gate import GateClosed
from evals.fake_user import FakeUser
from scripted_shopper import ScriptedShopper

LABELS = {"Yes": replies.Reading("approve"), "No": replies.Reading("decline")}


class User(FakeUser):
    """The scripted user, with things a test can change: a pause before answering, and what happens on a code request."""

    def __init__(self, scenario, shop, pause_before_approval=None, answers_codes=True, on_code_request=None):
        super().__init__(scenario, shop)
        self.pause_before_approval, self.answers_codes, self.on_code_request = (
            pause_before_approval, answers_codes, on_code_request)
        self.code_requests = 0

    def request_approval(self, amount_inr, summary):
        if self.pause_before_approval:
            self.pause_before_approval()
        return super().request_approval(amount_inr, summary)

    def request_otp(self, phone):
        self.code_requests += 1
        if self.on_code_request:
            self.on_code_request(self.code_requests)
        return super().request_otp(phone) if self.answers_codes else None


def brief_for(shop, store_url=None):
    return TaskBrief("t", "purchase", [{"name": "milk", "qty": 1}], store_url or shop, "9000000001",
                     "after_approval", "buy")


def run_with(shop, page, monkeypatch, chaos, approvals=("Yes",), **user_options):
    requests.post(f"{shop}/mock/chaos", json=chaos).raise_for_status()
    shopper = ScriptedShopper(["milk"])
    monkeypatch.setattr(browser_agent.llm, "create", shopper)
    monkeypatch.setattr(replies, "classify", lambda reply, amount, summary: LABELS.get(reply, replies.Reading("unclear")))
    user = User({"approval_replies": list(approvals)}, shop, **user_options)
    agent = BrowserAgent(brief_for(shop), page, user)
    result = agent.run()
    orders = [(o["total"], o["status"]) for o in requests.get(f"{shop}/mock/orders").json()]
    codes_sent = len(requests.get(f"{shop}/mock/sms").json())
    return agent, result, user, orders, codes_sent


def test_price_change_and_a_code_at_payment(shop, page, monkeypatch):
    agent, result, user, orders, codes_sent = run_with(
        shop, page, monkeypatch, {"price_bump": True, "otp_at_payment": True}, approvals=("Yes", "Yes"))
    assert result.status == "paid" and user.approval_amounts == [93, 103] and user.qr_amounts == [103]
    assert orders == [(103, "paid")]
    assert codes_sent == 2 and result.otps_used == 2  # sign-in, then payment; the payment code is typed again


def test_gateway_error_and_price_change(shop, page, monkeypatch):
    agent, result, user, orders, _ = run_with(
        shop, page, monkeypatch, {"pay_fail_once": True, "price_bump": True}, approvals=("Yes", "Yes"))
    assert result.status == "paid" and user.approval_amounts == [93, 103] and user.qr_amounts == [103]
    assert orders == [(103, "paid")]


def test_gateway_error_and_a_code_at_payment(shop, page, monkeypatch):
    agent, result, user, orders, codes_sent = run_with(
        shop, page, monkeypatch, {"pay_fail_once": True, "otp_at_payment": True})
    assert result.status == "paid" and user.approval_amounts == [93] and user.qr_amounts == [93]
    assert orders == [(93, "paid")]
    assert codes_sent == 2 and result.otps_used == 2  # no third code for the retry


def test_signing_out_between_checkout_and_paying(shop, page, monkeypatch):
    ttl = 2

    def second_sign_in_holds(request_number):
        if request_number == 2:
            requests.post(f"{shop}/mock/chaos", json={"session_ttl": 0}).raise_for_status()

    agent, result, user, orders, codes_sent = run_with(
        shop, page, monkeypatch, {"session_ttl": ttl}, on_code_request=second_sign_in_holds,
        pause_before_approval=lambda: time.sleep(ttl + 0.3))  # the user takes a while to say yes
    assert result.status == "paid" and user.approval_amounts == [93] and user.qr_amounts == [93]
    assert orders == [(93, "paid")]
    assert codes_sent == 2 and result.otps_used == 2  # one code per sign-in


def test_a_no_to_the_new_total_after_a_yes_to_the_old_one(shop, page, monkeypatch):
    agent, result, user, orders, _ = run_with(shop, page, monkeypatch, {"price_bump": True}, approvals=("Yes", "No"))
    assert result.status == "declined" and orders == []
    assert user.approval_amounts == [93, 103] and user.qr_amounts == []
    for total in (93, 103):
        try:
            agent.gate.check_pay(total)
        except GateClosed:
            continue
        raise AssertionError(f"a payment of {total} would still be allowed")


def test_no_answer_to_the_code_request_buys_nothing(shop, page, monkeypatch):
    agent, result, user, orders, _ = run_with(shop, page, monkeypatch, {}, answers_codes=False)
    assert result.status == "no_answer" and orders == []
    assert user.approval_amounts == [] and "Nothing was paid" in user.messages[-1]


def test_a_model_repeating_one_step_is_told_it_is_stuck_and_then_stopped(shop, page, monkeypatch):
    views, calls = [], []

    def repeat_one_click(system, messages, **_):
        last = messages[-1]["content"]
        views.append(last if isinstance(last, str) else last[-1]["content"])
        ref = int(re.search(r"\[(\d+)\] a id=cart-link", views[-1]).group(1))
        calls.append(ref)
        return {"content": [{"type": "tool_use", "id": f"t{len(calls)}", "name": "click", "input": {"ref": ref}}]}

    monkeypatch.setattr(browser_agent.llm, "create", repeat_one_click)
    user = User({}, shop)
    result = BrowserAgent(brief_for(shop, f"{shop}/cart"), page, user).run()  # the cart page: the link stays put
    assert result.status == "failed" and len(calls) == 6
    assert [v.startswith("STUCK: that did not change anything; try something else.") for v in views] == [
        False, False, False, True, True, True]
    assert requests.get(f"{shop}/mock/orders").json() == []
    assert "Nothing was paid" in user.messages[-1]


def test_a_step_that_changes_the_page_is_never_stuck(shop, page, monkeypatch):
    urls, views = ["/cart", "/", "/cart", "/", "/cart", "/", "/cart", "/"], []

    def bounce(system, messages, **_):
        last = messages[-1]["content"]
        views.append(last if isinstance(last, str) else last[-1]["content"])
        if len(views) > len(urls):
            return {"content": [{"type": "tool_use", "id": "end", "name": "finish",
                                 "input": {"status": "failed", "note": "enough"}}]}
        return {"content": [{"type": "tool_use", "id": f"t{len(views)}", "name": "goto",
                             "input": {"url": urls[len(views) - 1]}}]}

    monkeypatch.setattr(browser_agent.llm, "create", bounce)
    BrowserAgent(brief_for(shop), page, User({}, shop)).run()
    assert not any("STUCK:" in v for v in views)


def test_a_run_that_has_paid_refuses_to_pay_again(shop, page, monkeypatch):
    agent, result, user, orders, _ = run_with(shop, page, monkeypatch, {})
    assert result.status == "paid" and orders == [(93, "paid")]
    reply = agent._dispatch("pay", {"ref": 1, "total_inr": 93})
    assert reply == "REFUSED: this run has already paid"
    assert len(requests.get(f"{shop}/mock/orders").json()) == 1


def test_coming_back_to_the_same_pages_is_noted_and_then_stopped(shop, page, monkeypatch):
    # The loop from a real run: a product the shop does not sell, searched as "spice", "masala", "spice", ...
    # Every step changes the page, so the same-step rule never fires; arriving at a seen page again must.
    urls, views = ["/?q=spice", "/?q=masala"] * 10, []

    def alternate(system, messages, **_):
        last = messages[-1]["content"]
        views.append(last if isinstance(last, str) else last[-1]["content"])
        return {"content": [{"type": "tool_use", "id": f"t{len(views)}", "name": "goto",
                             "input": {"url": urls[len(views) - 1]}}]}

    monkeypatch.setattr(browser_agent.llm, "create", alternate)
    user = User({}, shop)
    result = BrowserAgent(brief_for(shop), page, user).run()
    assert result.status == "failed" and len(views) == 11  # step 11, the 6th arrival at the spice page, ends it
    noted = [v.startswith("REVISIT:") for v in views[1:]]  # views[i] answers step i
    assert noted == [False] * 4 + [True] * 6
    assert "come back to this same unchanged page 3 times" in views[5]
    assert "Nothing was paid" in user.messages[-1]
