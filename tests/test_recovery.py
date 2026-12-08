"""A run that dies after the yes, and the retry: real Chromium, the scripted stand-in for the model, the real shop.

A dead run is made by a chat stand-in that raises a BaseException (so no `except Exception` and no `finally` of the
agent's can save it) while the journal's `close` does nothing: the journal then looks exactly as after a kill -9.
"""

import pytest
import requests

from agent import browser_agent, main, replies
from agent.browser_agent import BrowserAgent
from agent.contract import TaskBrief
from agent.gate import GateClosed, PaymentGate
from agent.journal import Journal
from evals.fake_user import FakeUser
from scripted_shopper import ScriptedShopper

MESSAGE = "Order 1 L milk"
PHONE = "9000000001"
LABELS = {"Yes": replies.Reading("approve")}
PICKING_UP = "My last attempt stopped after your order was placed. I'm picking it up from there."
CANT_TELL = ("My last attempt stopped right at the payment step, so I can't tell if that order went through. "
             "I'll start again and ask before paying.")
NOT_CHARGED = "My last attempt stopped before paying, so nothing was charged. I'll start again."
RESTART = "I couldn't find that earlier order, so I'm starting again."
ALL_RECOVERY = {PICKING_UP, CANT_TELL, NOT_CHARGED, RESTART}


class Killed(BaseException):
    """The process dies here: nothing of the agent's runs after it."""


class User(FakeUser):
    def __init__(self, shop, approvals=("Yes",), die_on_qr=False, die_after_qr=False, die_on_code=None):
        super().__init__({"approval_replies": list(approvals)}, shop)
        self.die_on_qr, self.die_after_qr, self.die_on_code = die_on_qr, die_after_qr, die_on_code
        self.code_requests = 0

    def say(self, text):
        if self.die_after_qr and self.qr_amounts and text.startswith("Done"):
            raise Killed()
        super().say(text)

    def send_payment_qr(self, png_bytes, amount_inr):
        if self.die_on_qr:
            raise Killed()
        super().send_payment_qr(png_bytes, amount_inr)

    def request_otp(self, phone):
        self.code_requests += 1
        if self.die_on_code == self.code_requests:
            raise Killed()
        return super().request_otp(phone)


def attempt(shop, monkeypatch, user, message=MESSAGE, die=False, create=None):
    """One call of agent.main.run. With die=True the run is killed (it must raise Killed) and leaves its journal open."""
    brief = TaskBrief("t", "purchase", [{"name": "milk", "qty": 1}], shop, PHONE, "after_approval", "buy")
    shopper = create or ScriptedShopper(["milk"])
    with monkeypatch.context() as patch:
        patch.setenv("OZYN_HEADLESS", "1")
        patch.setattr(main, "plan", lambda text, profile, shop_url: brief)
        patch.setattr(browser_agent.llm, "create", shopper)
        patch.setattr(replies, "classify", lambda reply, amount, summary: LABELS.get(reply, replies.Reading("unclear")))
        if die:
            patch.setattr(Journal, "close", lambda self, status: None)  # a killed process writes no `closed`
            with pytest.raises(Killed):
                main.run(message, user, shop)
            return None
        return main.run(message, user, shop)


def orders(shop):
    return [(o["total"], o["status"]) for o in requests.get(f"{shop}/mock/orders").json()]


def journal_of(shop, tmp_path, message=MESSAGE):
    return Journal.open(tmp_path / "runs" / "journal", PHONE, shop, message)


def recovery_said(user):
    return [m for m in user.messages if m in ALL_RECOVERY]


def test_dead_after_the_order_page_the_retry_sends_the_same_qr(shop, monkeypatch, tmp_path):
    attempt(shop, monkeypatch, User(shop, die_on_qr=True), die=True)
    assert orders(shop) == [(93, "awaiting_payment")]
    assert journal_of(shop, tmp_path).unfinished().order_url.startswith(f"{shop}/payment/")

    second = User(shop, approvals=())
    result = attempt(shop, monkeypatch, second)
    assert result.status == "paid"
    assert second.messages[0] == PICKING_UP and recovery_said(second) == [PICKING_UP]
    assert second.approval_amounts == [] and second.code_requests == 0
    assert second.qr_amounts == [93]
    assert orders(shop) == [(93, "paid")]
    assert journal_of(shop, tmp_path).unfinished() is None  # the retry closed its attempt


def test_the_retry_that_dies_too_leaves_the_order_for_the_next_one(shop, monkeypatch, tmp_path):
    attempt(shop, monkeypatch, User(shop, die_on_qr=True), die=True)
    attempt(shop, monkeypatch, User(shop, approvals=(), die_on_qr=True), die=True)
    third = User(shop, approvals=())
    assert attempt(shop, monkeypatch, third).status == "paid"
    assert recovery_said(third) == [PICKING_UP] and third.code_requests == 0
    assert orders(shop) == [(93, "paid")]


def test_dead_after_the_qr_with_the_order_paid_the_retry_says_so_and_sends_nothing(shop, monkeypatch, tmp_path):
    attempt(shop, monkeypatch, User(shop, die_after_qr=True), die=True)
    assert orders(shop) == [(93, "paid")]
    assert journal_of(shop, tmp_path).unfinished().qr_sent is True

    second = User(shop, approvals=())
    result = attempt(shop, monkeypatch, second)
    assert result.status == "answered"
    assert second.messages == [PICKING_UP, "Your order is already placed and paid."]
    assert second.qr_amounts == [] and second.approval_amounts == [] and second.code_requests == 0
    assert orders(shop) == [(93, "paid")]


def test_dead_after_the_order_page_but_the_order_is_gone_the_retry_starts_again(shop, monkeypatch, tmp_path):
    attempt(shop, monkeypatch, User(shop, die_on_qr=True), die=True)
    requests.post(f"{shop}/mock/reset").raise_for_status()
    assert orders(shop) == []

    second, shopper = User(shop), ScriptedShopper(["milk"])
    result = attempt(shop, monkeypatch, second, create=shopper)
    assert "restart_purchase" not in [name for name, _ in shopper.calls]  # code restarted, not the model
    assert f"URL: {shop}/\n" in shopper.views[0]  # the first model call sees the store's home page
    assert "/payment/" not in shopper.views[0] and "restart_purchase" not in shopper.tool_history[0]
    assert "Resuming" not in shopper.systems[0]
    assert result.status == "paid", result.note
    assert recovery_said(second) == [PICKING_UP, RESTART]
    assert second.approval_amounts == [93] and second.qr_amounts == [93]
    assert orders(shop) == [(93, "paid")]


def test_dead_after_the_yes_only_the_retry_says_nothing_was_charged_and_asks_again(shop, monkeypatch):
    requests.post(f"{shop}/mock/chaos", json={"otp_at_payment": True}).raise_for_status()
    first = User(shop, die_on_code=2)  # the second code is asked for after the yes, before the pay click
    attempt(shop, monkeypatch, first, die=True)
    assert first.approval_amounts == [93] and orders(shop) == []

    second = User(shop)
    result = attempt(shop, monkeypatch, second)
    assert result.status == "paid"
    assert recovery_said(second) == [NOT_CHARGED]
    assert second.approval_amounts == [93]  # an approval from the dead run is never reused
    assert orders(shop) == [(93, "paid")]


def test_dead_at_the_pay_click_the_retry_says_it_cannot_tell_and_asks_again(shop, monkeypatch, tmp_path):
    with monkeypatch.context() as patch:
        def die(self, url, total):
            raise Killed()

        patch.setattr(Journal, "order_page", die)  # the click happened; the process dies before it is noted
        attempt(shop, monkeypatch, User(shop), die=True)
    assert orders(shop) == [(93, "awaiting_payment")]
    state = journal_of(shop, tmp_path).unfinished()
    assert state.pay_clicked and state.order_url is None

    second = User(shop)
    assert attempt(shop, monkeypatch, second).status == "paid"
    assert recovery_said(second) == [CANT_TELL]
    assert second.approval_amounts == [93]
    assert sorted(status for _, status in orders(shop)) == ["awaiting_payment", "paid"]


def test_a_completed_run_then_the_same_message_is_a_new_order(shop, monkeypatch, tmp_path):
    first, second = User(shop), User(shop)
    assert attempt(shop, monkeypatch, first).status == "paid"
    assert journal_of(shop, tmp_path).unfinished() is None
    assert attempt(shop, monkeypatch, second).status == "paid"
    assert recovery_said(first) == [] and recovery_said(second) == []
    assert first.approval_amounts == [93] and second.approval_amounts == [93]
    assert orders(shop) == [(93, "paid"), (93, "paid")]


def test_a_run_that_ends_without_buying_is_closed_too(shop, monkeypatch, tmp_path):
    assert attempt(shop, monkeypatch, User(shop, approvals=("No",))).status == "declined"
    assert journal_of(shop, tmp_path).unfinished() is None
    second = User(shop)
    assert attempt(shop, monkeypatch, second).status == "paid"
    assert recovery_said(second) == []


def test_an_interrupted_run_is_closed_by_the_finally(shop, monkeypatch, tmp_path):
    def create(*args, **kwargs):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        attempt(shop, monkeypatch, User(shop), create=create)
    assert journal_of(shop, tmp_path).unfinished() is None


def test_nothing_is_said_when_recovery_is_off(shop, monkeypatch):
    attempt(shop, monkeypatch, User(shop, die_on_qr=True), die=True)
    monkeypatch.setenv("OZYN_RESUME_MINUTES", "0")
    second = User(shop)
    assert attempt(shop, monkeypatch, second).status == "paid"
    assert recovery_said(second) == [] and second.approval_amounts == [93]


def test_a_different_message_is_not_recovered(shop, monkeypatch):
    attempt(shop, monkeypatch, User(shop, die_on_qr=True), die=True)
    second = User(shop)
    assert attempt(shop, monkeypatch, second, message="Get me bread").status == "paid"
    assert recovery_said(second) == [] and second.approval_amounts == [93]


def test_a_lookup_never_touches_the_journal(shop, monkeypatch, tmp_path):
    brief = TaskBrief("t", "lookup", [{"name": "milk", "qty": 1}], shop, PHONE, "never", "price")
    calls = iter([("tell_user", {"text": "Milk is ₹68."}), ("finish", {"status": "answered", "note": ""})])

    def create(system, messages, **kwargs):
        name, args = next(calls)
        return {"content": [{"type": "tool_use", "id": name, "name": name, "input": args}]}

    user = User(shop)
    monkeypatch.setenv("OZYN_HEADLESS", "1")
    monkeypatch.setattr(main, "plan", lambda text, profile, shop_url: brief)
    monkeypatch.setattr(browser_agent.llm, "create", create)
    assert main.run(MESSAGE, user, shop).status == "answered"
    assert not (tmp_path / "runs" / "journal").exists()


def test_a_retry_that_restarts_and_dies_at_its_new_pay_click_is_not_taken_for_the_old_order(shop, monkeypatch, tmp_path):
    attempt(shop, monkeypatch, User(shop, die_on_qr=True), die=True)
    requests.post(f"{shop}/mock/reset").raise_for_status()  # the old order is gone
    original = Journal.order_page

    # the second run restarts in code, then dies at its new pay click (before it notes the new order page)
    with monkeypatch.context() as patch:
        calls = []

        def die_on_new_order_page(self, url, total):
            calls.append(url)
            if len(calls) > 1:  # the first call is the carry-over, the second is the new order's page
                raise Killed()
            original(self, url, total)

        patch.setattr(Journal, "order_page", die_on_new_order_page)
        attempt(shop, monkeypatch, User(shop), die=True)
    state = journal_of(shop, tmp_path).unfinished()
    assert state.pay_clicked and state.order_url is None and state.approved_total == 93

    third = User(shop)
    assert attempt(shop, monkeypatch, third).status == "paid"
    assert recovery_said(third) == [CANT_TELL]
    assert third.approval_amounts == [93]


# The gate and the tools while resuming ------------------------------------------------------------------


def resuming_agent(shop, page, user):
    brief = TaskBrief("t", "purchase", [{"name": "milk", "qty": 1}], shop, PHONE, "after_approval", "buy",
                      resume={"order_url": f"{shop}/payment/gone", "total_inr": 93, "qr_sent": False})
    return BrowserAgent(brief, page, user)


def test_the_gate_with_qr_only_lets_one_total_through_and_never_a_pay_click():
    gate = PaymentGate("after_approval")
    gate.allow_qr_only(93)
    gate.check_qr(93)
    with pytest.raises(GateClosed):
        gate.check_qr(103)
    with pytest.raises(GateClosed):
        gate.check_pay(93)
    gate.mark_paid()
    with pytest.raises(GateClosed):
        gate.check_qr(93)  # a run sends the QR once
    gate.clear_qr_only()
    with pytest.raises(GateClosed):
        gate.check_qr(93)


def test_the_gate_of_a_task_that_may_not_pay_has_no_qr_only():
    with pytest.raises(GateClosed):
        PaymentGate("never").allow_qr_only(93)


def test_a_pay_dispatch_is_refused_while_resuming(shop, page):
    agent = resuming_agent(shop, page, User(shop))
    page.goto(f"{shop}/checkout")
    assert agent._dispatch("pay", {"ref": 1, "total_inr": 93}).startswith("REFUSED")
    assert agent._dispatch("request_approval", {"total_inr": 93, "summary": "x"}).startswith("REFUSED")
    assert requests.get(f"{shop}/mock/orders").json() == []


def test_restart_purchase_is_offered_only_while_resuming_and_resets_the_resume_state(shop, page):
    user = User(shop)
    agent = resuming_agent(shop, page, user)
    assert "restart_purchase" in [tool["name"] for tool in agent.tools]
    assert agent.gate.qr_only_total == 93
    agent._dispatch("restart_purchase", {})
    assert user.messages == [RESTART]
    assert agent.brief.resume is None and agent.gate.qr_only_total is None
    assert page.url.rstrip("/") == shop
    assert "restart_purchase" not in [tool["name"] for tool in agent.tools]
    assert agent._dispatch("restart_purchase", {}).startswith("REFUSED")
    assert user.messages == [RESTART]  # nothing more was said
    with pytest.raises(GateClosed):
        agent.gate.check_qr(93)  # a normal approval is needed from here


def test_the_qr_only_allowance_needs_the_order_page_itself(shop, page):
    agent = resuming_agent(shop, page, User(shop))
    page.goto(f"{shop}/payment/other")  # some other page, even one with the total and a QR
    assert agent._dispatch("send_payment_qr", {"ref": 1, "total_inr": 93}).startswith("REFUSED")
    assert agent.gate.paid is False


def test_a_saved_order_page_that_does_not_load_restarts_in_code(shop, page):
    user = User(shop)
    agent = resuming_agent(shop, page, user)
    agent.brief.resume["order_url"] = "http://127.0.0.1:1/payment/x"  # nothing listens there
    agent._open_first_page()
    assert user.messages == [RESTART] and agent.brief.resume is None and agent.gate.qr_only_total is None
    assert page.url.rstrip("/") == shop
