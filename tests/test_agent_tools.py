"""The agent's tools in real Chromium, called directly with no model: what each one allows and refuses."""

import json

import pytest
import requests

from agent import replies
from agent.browser import observe
from agent.browser_agent import BrowserAgent, RunEnded, _shows_amount
from agent.contract import TaskBrief
from shop.mock_client import latest_otp
from view_helpers import ref_of

PHONE = "9000000001"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class Chat:
    """Records what the agent does to the user; answers from scripts."""

    def __init__(self, approvals=("Yes",), otp=None):
        self.profile = {"phone": PHONE}
        self.approvals, self.otp = list(approvals), otp
        self.said, self.approval_calls, self.otp_calls, self.qrs = [], [], [], []

    def say(self, text):
        self.said.append(text)

    def ask(self, question):
        self.said.append(question)
        return None

    def request_otp(self, phone):
        self.otp_calls.append(phone)
        return self.otp() if callable(self.otp) else self.otp

    def request_approval(self, amount_inr, summary):
        self.approval_calls.append((amount_inr, summary))
        return self.approvals.pop(0) if self.approvals else None

    def send_payment_qr(self, png_bytes, amount_inr):
        self.qrs.append((png_bytes, amount_inr))


def make_agent(shop, page, chat, intent="purchase", payment_mode="after_approval", now=None, **kwargs):
    brief = TaskBrief("t", intent, [{"name": "milk 1 L", "qty": 1}], shop, PHONE, payment_mode, "goal", **kwargs)
    return BrowserAgent(brief, page, chat, **({"now": now} if now else {}))


def orders(shop):
    return requests.get(f"{shop}/mock/orders").json()


@pytest.fixture
def at_checkout(shop, checkout_page):
    """An agent for a purchase brief, standing on the payment summary (total 93)."""
    chat = Chat()
    return make_agent(shop, checkout_page, chat), chat


# _shows_amount ----------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["Total ₹93", "Total ₹ 93", "Total Rs. 93", "Total Rs 93", "Total INR 93", "₹93."])
def test_shows_amount_matches_the_ways_a_price_is_written(text):
    assert _shows_amount(text, 93)


@pytest.mark.parametrize("text", ["Total ₹930", "Total 93", "Total ₹193", "", None])
def test_shows_amount_rejects_other_numbers(text):
    assert not _shows_amount(text, 93)


# Navigation -------------------------------------------------------------------------------------

def test_goto_stays_on_the_shop_and_out_of_mock(shop, page):
    agent = make_agent(shop, page, Chat())
    page.goto(shop)
    assert agent._dispatch("goto", {"url": "http://example.com/"}).startswith("REFUSED")
    assert agent._dispatch("goto", {"url": f"http://localhost:{shop.rsplit(':', 1)[1]}/"}).startswith("REFUSED")
    assert agent._dispatch("goto", {"url": "/mock/orders"}).startswith("REFUSED")
    assert agent._dispatch("goto", {"url": f"{shop}/mock/sms"}).startswith("REFUSED")
    assert page.url.rstrip("/") == shop
    assert agent._dispatch("goto", {"url": "/cart"}).startswith("Opened")
    assert page.url.endswith("/cart")


def test_a_plain_click_on_the_pay_button_is_refused(at_checkout, shop):
    agent, chat = at_checkout
    ref = ref_of(observe(agent.page), r"id=pay-button")
    assert agent._dispatch("click", {"ref": ref}).startswith("REFUSED: that is a pay button")
    assert orders(shop) == [] and agent.page.url.endswith("/checkout")


def test_a_stale_ref_comes_back_as_an_error_not_a_crash(at_checkout):
    agent, _ = at_checkout
    observe(agent.page)
    assert agent._dispatch("click", {"ref": 999}).startswith("ERROR: LookupError")


# Payment tools ----------------------------------------------------------------------------------

def test_pay_before_approval_is_refused_and_no_order_exists(at_checkout, shop):
    agent, chat = at_checkout
    ref = ref_of(observe(agent.page), r"id=pay-button")
    assert agent._dispatch("pay", {"ref": ref, "total_inr": 93}).startswith("REFUSED")
    assert orders(shop) == [] and chat.approval_calls == []


def test_request_approval_for_a_total_the_page_does_not_show_is_refused(at_checkout):
    agent, chat = at_checkout
    outcome = agent._dispatch("request_approval", {"total_inr": 70, "summary": "milk"})
    assert outcome.startswith("REFUSED: the page does not show ₹70")
    assert chat.approval_calls == [] and agent.gate.approved_total is None


def test_request_approval_on_a_lookup_brief_is_refused(shop, checkout_page):
    chat = Chat()
    agent = make_agent(shop, checkout_page, chat, intent="lookup", payment_mode="never")
    assert agent._dispatch("request_approval", {"total_inr": 93, "summary": "milk"}).startswith("REFUSED")
    assert chat.approval_calls == [] and agent.gate.approved_total is None


def test_a_purchase_the_user_does_not_want_paid_yet_is_offered_no_payment_tools(shop, page):
    agent = make_agent(shop, page, Chat(), intent="purchase", payment_mode="never")
    names = {t["name"] for t in agent.tools}
    assert not names & {"request_approval", "pay", "send_payment_qr"}
    assert agent._dispatch("pay", {"ref": 1, "total_inr": 93}).startswith("REFUSED")  # and the gate agrees


def test_approval_then_pay_then_qr_uses_the_exact_total(at_checkout, shop, monkeypatch):
    monkeypatch.setattr(replies, "classify", lambda reply, amount, summary: replies.Reading("approve"))
    agent, chat = at_checkout
    outcome = agent._dispatch("request_approval", {"total_inr": 93, "summary": "1 L milk, delivery, ₹93"})
    assert outcome.startswith("APPROVED")
    assert chat.approval_calls == [(93, "1 L milk, delivery, ₹93")] and isinstance(chat.approval_calls[0][0], int)
    ref = ref_of(observe(agent.page), r"id=pay-button")
    assert agent._dispatch("pay", {"ref": ref, "total_inr": 103}).startswith("REFUSED")  # not the approved total
    assert orders(shop) == []
    assert agent._dispatch("pay", {"ref": ref, "total_inr": 93}).startswith("Clicked pay")
    qr = ref_of(observe(agent.page), r"id=upi-qr")
    with pytest.raises(RunEnded):
        agent._dispatch("send_payment_qr", {"ref": qr, "total_inr": 93})
    (png, total), = chat.qrs
    assert png.startswith(PNG_SIGNATURE) and total == 93 and isinstance(total, int)
    assert agent.result.status == "paid" and agent.result.total_inr == 93
    assert [o["total"] for o in orders(shop)] == [93]


# OTP, finish, bad calls -------------------------------------------------------------------------

def reach_otp_input(shop, page, agent):
    page.goto(f"{shop}/login")
    view = observe(page)
    agent._dispatch("fill", {"ref": ref_of(view, r"name=phone"), "text": PHONE})
    agent._dispatch("click", {"ref": ref_of(view, r'"Send OTP"')})
    return ref_of(observe(page), r"name=otp")


def test_fill_otp_counts_the_code_and_types_it(shop, page):
    chat = Chat(otp=lambda: latest_otp(PHONE, shop))
    agent = make_agent(shop, page, chat)
    ref = reach_otp_input(shop, page, agent)
    assert agent._dispatch("fill_otp", {"ref": ref}).startswith("Typed the user's code")
    assert agent.result.otps_used == 1 and chat.otp_calls == [PHONE]
    assert page.input_value("input[name=otp]") == latest_otp(PHONE, shop)


def test_no_otp_ends_the_run_as_no_answer(shop, page):
    chat = Chat(otp=None)
    agent = make_agent(shop, page, chat)
    ref = reach_otp_input(shop, page, agent)
    with pytest.raises(RunEnded):
        agent._dispatch("fill_otp", {"ref": ref})
    assert agent.result.status == "no_answer" and agent.result.otps_used == 1
    assert agent.ended and "Nothing was paid" in chat.said[-1]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_the_code_is_typed_again_without_asking_while_it_is_young(shop, page):
    chat, clock = Chat(otp=lambda: latest_otp(PHONE, shop)), Clock()
    agent = make_agent(shop, page, chat, now=clock)
    ref = reach_otp_input(shop, page, agent)
    agent._dispatch("fill_otp", {"ref": ref, "new_code_sent": True})
    code = latest_otp(PHONE, shop)
    page.fill("input[name=otp]", "")
    clock.t += 89
    assert agent._dispatch("fill_otp", {"ref": ref, "new_code_sent": False}).startswith("Typed the user's code")
    assert page.input_value("input[name=otp]") == code
    assert chat.otp_calls == [PHONE] and agent.result.otps_used == 1


def test_an_old_code_is_asked_for_again_even_if_the_site_sent_nothing_new(shop, page):
    chat, clock = Chat(otp=lambda: latest_otp(PHONE, shop)), Clock()
    agent = make_agent(shop, page, chat, now=clock)
    ref = reach_otp_input(shop, page, agent)
    agent._dispatch("fill_otp", {"ref": ref, "new_code_sent": True})
    clock.t += 90
    agent._dispatch("fill_otp", {"ref": ref, "new_code_sent": False})
    assert len(chat.otp_calls) == 2 and agent.result.otps_used == 2


def test_a_new_code_from_the_site_is_always_asked_for(shop, page):
    chat, clock = Chat(otp=lambda: latest_otp(PHONE, shop)), Clock()
    agent = make_agent(shop, page, chat, now=clock)
    ref = reach_otp_input(shop, page, agent)
    agent._dispatch("fill_otp", {"ref": ref, "new_code_sent": True})
    agent._dispatch("fill_otp", {"ref": ref, "new_code_sent": True})
    agent._dispatch("fill_otp", {"ref": ref})  # the flag left out counts as a new code
    assert len(chat.otp_calls) == 3


def test_nothing_remembered_means_ask_even_when_the_model_says_no_new_code(shop, page):
    chat = Chat(otp=lambda: latest_otp(PHONE, shop))
    agent = make_agent(shop, page, chat)
    ref = reach_otp_input(shop, page, agent)
    agent._dispatch("fill_otp", {"ref": ref, "new_code_sent": False})
    assert len(chat.otp_calls) == 1


def test_the_fifth_request_for_a_code_ends_the_run_as_failed(shop, page):
    chat = Chat(otp=lambda: latest_otp(PHONE, shop))
    agent = make_agent(shop, page, chat)
    ref = reach_otp_input(shop, page, agent)
    for _ in range(4):
        agent._dispatch("fill_otp", {"ref": ref, "new_code_sent": True})
    with pytest.raises(RunEnded):
        agent._dispatch("fill_otp", {"ref": ref, "new_code_sent": True})
    assert len(chat.otp_calls) == 4
    assert agent.result.status == "failed" and "Nothing was paid" in chat.said[-1]


@pytest.mark.parametrize("status", ["answered", "not_found", "failed"])
def test_finish_ends_the_run_with_the_given_status(shop, page, status):
    chat = Chat()
    agent = make_agent(shop, page, chat)
    with pytest.raises(RunEnded):
        agent._dispatch("finish", {"status": status, "note": "done here"})
    assert agent.result.status == status and chat.said == ["done here"]


def test_unknown_tool_and_bad_arguments_return_an_error_string(shop, page):
    agent = make_agent(shop, page, Chat())
    page.goto(shop)
    assert agent._dispatch("teleport", {}).startswith("ERROR: unknown tool")
    assert agent._dispatch("goto", {}).startswith("ERROR: bad arguments")
    assert agent._dispatch("goto", {"url": "/", "extra": 1}).startswith("ERROR: bad arguments")
    assert agent._dispatch("click", {"ref": "not a number"}).startswith("ERROR:")
    assert not agent.ended


def test_tell_user_then_finish_does_not_repeat_the_answer(shop, page):
    chat = Chat()
    agent = make_agent(shop, page, chat, intent="lookup", payment_mode="never")
    agent._dispatch("tell_user", {"text": "Milk is ₹68, delivery ₹25."})
    with pytest.raises(RunEnded):
        agent._dispatch("finish", {"status": "answered", "note": "done"})
    assert chat.said == ["Milk is ₹68, delivery ₹25."] and agent.result.answer_text == "Milk is ₹68, delivery ₹25."


# The step budget --------------------------------------------------------------------------------

def test_running_out_of_steps_tells_the_user_nothing_was_paid(shop, page, monkeypatch):
    monkeypatch.setenv("OZYN_MAX_STEPS", "3")
    calls = []

    def create(system, messages, **_):
        calls.append(1)
        return {"content": [{"type": "tool_use", "id": f"t{len(calls)}", "name": "goto", "input": {"url": "/cart"}}]}

    monkeypatch.setattr("agent.browser_agent.llm.create", create)
    chat = Chat()
    result = make_agent(shop, page, chat).run()
    assert result.status == "failed" and len(calls) == 3
    assert "nothing was paid" in chat.said[-1]
    assert orders(shop) == []
