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


def test_an_approval_for_a_line_amount_cannot_pay_the_button_for_the_total(at_checkout, shop, monkeypatch):
    monkeypatch.setattr(replies, "classify", lambda reply, amount, summary: replies.Reading("approve"))
    agent, chat = at_checkout
    assert agent._dispatch("request_approval", {"total_inr": 68, "summary": "milk"}).startswith("APPROVED")  # ₹68 is a line
    ref = ref_of(observe(agent.page), r"id=pay-button")
    outcome = agent._dispatch("pay", {"ref": ref, "total_inr": 68})
    assert outcome.startswith("REFUSED: that is not the pay button for ₹68")
    assert orders(shop) == []


def test_pay_refuses_a_control_that_is_not_a_pay_button(at_checkout, shop):
    agent, chat = at_checkout
    agent.gate.approve(93)
    cart = ref_of(observe(agent.page), r"id=cart-link")
    assert agent._dispatch("pay", {"ref": cart, "total_inr": 93}).startswith("REFUSED: [")
    assert orders(shop) == [] and agent.page.url.endswith("/checkout")


def test_the_qr_tool_is_refused_on_the_checkout_page_and_on_a_non_image(at_checkout, shop):
    agent, chat = at_checkout
    agent.gate.approve(93)
    pay_button = ref_of(observe(agent.page), r"id=pay-button")
    assert agent._dispatch("send_payment_qr", {"ref": pay_button, "total_inr": 93}).startswith("REFUSED")
    assert chat.qrs == [] and not agent.ended and not agent.gate.paid


def test_the_qr_tool_needs_the_page_to_show_the_approved_total(at_checkout, shop):
    agent, chat = at_checkout
    agent.gate.approve(93)
    ref = ref_of(observe(agent.page), r"id=pay-button")
    assert agent._dispatch("pay", {"ref": ref, "total_inr": 93}).startswith("Clicked pay")
    qr = ref_of(observe(agent.page), r"id=upi-qr")
    assert agent._dispatch("send_payment_qr", {"ref": qr, "total_inr": 68}).startswith("REFUSED")  # approved 93 only
    agent.gate.approve(68)  # even an approved total must be the one on the page
    assert agent._dispatch("send_payment_qr", {"ref": qr, "total_inr": 68}).startswith("REFUSED: the page does not show ₹68")
    assert chat.qrs == []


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


# A model turn without exactly one tool call ----------------------------------------------------------

def assert_valid_history(messages):
    """Roles alternate, and every tool_use id is answered by a tool_result in the very next user message."""
    assert messages[0]["role"] == "user"
    for before, after in zip(messages, messages[1:]):
        assert before["role"] != after["role"]
    for index, message in enumerate(messages):
        if message["role"] != "assistant":
            continue
        assert message["content"], "an assistant message must not be empty"
        wanted = {b["id"] for b in message["content"] if b.get("type") == "tool_use"}
        if wanted:
            answers = messages[index + 1]["content"]
            assert wanted == {p["tool_use_id"] for p in answers if p.get("type") == "tool_result"}


def run_scripted(shop, page, monkeypatch, turns):
    """Runs the agent against a list of model responses; returns the message list of every call."""
    seen = []

    def create(system, messages, **_):
        seen.append(json.loads(json.dumps(messages)))
        return turns.pop(0)

    monkeypatch.setattr("agent.browser_agent.llm.create", create)
    chat = Chat()
    result = make_agent(shop, page, chat).run()
    return result, seen, chat


FINISH = {"type": "tool_use", "id": "end", "name": "finish", "input": {"status": "failed", "note": "stop"}}


def test_an_empty_model_turn_is_not_stored_and_the_next_call_gets_a_nudge(shop, page, monkeypatch):
    result, seen, _ = run_scripted(shop, page, monkeypatch, [{"content": [], "stop_reason": "refusal"}, {"content": [FINISH]}])
    assert result.status == "failed" and len(seen) == 2
    second = seen[1]
    assert [m["role"] for m in second] == ["user"]  # nothing empty stored; the nudge joined the user turn
    assert second[0]["content"][-1]["text"].startswith("Call one of the tools.\n\nCurrent page:")
    assert_valid_history(second)


def test_a_text_only_turn_is_kept_and_followed_by_a_nudge(shop, page, monkeypatch):
    text = {"type": "text", "text": "Let me think."}
    result, seen, _ = run_scripted(shop, page, monkeypatch, [{"content": [text]}, {"content": [FINISH]}])
    second = seen[1]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    assert second[1]["content"] == [text] and second[2]["content"][-1]["text"].startswith("Call one of the tools.")
    assert_valid_history(second)


def test_the_call_after_an_empty_or_text_only_turn_still_has_a_current_page_view(shop, page, monkeypatch):
    from agent.browser_agent import _trimmed

    turns = [{"content": []}, {"content": [{"type": "text", "text": "hm"}]}, {"content": [FINISH]}]
    seen = []
    monkeypatch.setattr("agent.browser_agent.llm.create",
                        lambda system, messages, **_: (seen.append(_trimmed(messages)), turns.pop(0))[1])
    make_agent(shop, page, Chat()).run()
    for sent in seen[1:]:
        assert "Current page:" in json.dumps(sent[-1]["content"]) and "URL:" in json.dumps(sent[-1]["content"])


def test_empty_turns_count_as_steps(shop, page, monkeypatch):
    monkeypatch.setenv("OZYN_MAX_STEPS", "3")
    result, seen, chat = run_scripted(shop, page, monkeypatch, [{"content": []}] * 3)
    assert len(seen) == 3 and result.status == "failed" and "nothing was paid" in chat.said[-1]


def test_with_two_tool_calls_in_one_turn_only_the_first_runs(shop, page, monkeypatch):
    first = {"type": "tool_use", "id": "a", "name": "goto", "input": {"url": "/cart"}}
    second = {"type": "tool_use", "id": "b", "name": "goto", "input": {"url": "/"}}
    result, seen, _ = run_scripted(shop, page, monkeypatch, [{"content": [first, second]}, {"content": [FINISH]}])
    assert page.url.endswith("/cart")  # the second goto did not run
    history = seen[1]
    assert_valid_history(history)
    answers = {p["tool_use_id"]: p["content"] for p in history[2]["content"]}
    assert answers["a"].startswith("Opened") and answers["b"].startswith("SKIPPED: only one tool runs per turn")


def test_an_older_page_view_keeps_its_url_and_the_start_of_its_text():
    from agent.browser_agent import OMITTED, _trimmed

    view = "URL: http://shop/?q=spice\nTitle: FreshCart\n\nPage text:\nSearch No products match.\n\nElements:\n[1] a"
    messages = [{"role": "user", "content": "brief"},
                {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "goto", "input": {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a",
                                              "content": f"Opened it\n\nCurrent page:\n{view}"}]},
                {"role": "assistant", "content": [{"type": "tool_use", "id": "b", "name": "goto", "input": {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "b", "content": "latest"}]}]
    older = _trimmed(messages)[2]["content"][0]["content"]
    assert older == f"Opened it\n{OMITTED} It was http://shop/?q=spice, showing: Search No products match."
    assert "Elements:" not in older

    long_view = view.replace("No products match.", "x" * 500)
    messages[2]["content"][0]["content"] = f"Opened it\n\nCurrent page:\n{long_view}"
    assert _trimmed(messages)[2]["content"][0]["content"].endswith("x" * 193 + "…")
