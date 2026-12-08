"""agent.main.run end to end: it starts its own Chromium, and never raises.

Kept apart from the tests that use the shared `page` fixture: two sync Playwright sessions cannot overlap.
"""

import pytest
import requests

from agent import browser_agent, replies
from agent.contract import TaskBrief
from evals.fake_user import FakeUser
from scripted_shopper import ScriptedShopper


def run_main(shop, monkeypatch, create):
    from agent import main

    brief = TaskBrief("t", "purchase", [{"name": "milk", "qty": 1}], shop, "9000000001", "after_approval", "buy")
    monkeypatch.setenv("OZYN_HEADLESS", "1")
    monkeypatch.setattr(main, "plan", lambda message, profile, shop_url: brief)
    monkeypatch.setattr(browser_agent.llm, "create", create)
    user = FakeUser({}, shop)
    return main.run("Order 1 L milk", user, shop), user


def test_main_run_turns_an_unexpected_error_into_a_failed_result(shop, monkeypatch):
    def create(*args, **kwargs):
        raise RuntimeError("model went sideways")

    result, user = run_main(shop, monkeypatch, create)
    assert result.status == "failed" and "RuntimeError: model went sideways" in result.note
    assert len(user.messages) == 1 and "Nothing was paid" in user.messages[0]
    assert requests.get(f"{shop}/mock/orders").json() == []


def test_main_run_still_lets_ctrl_c_through(shop, monkeypatch):
    def create(*args, **kwargs):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_main(shop, monkeypatch, create)


def test_main_run_end_to_end_with_the_scripted_shopper(shop, monkeypatch):
    shopper = ScriptedShopper(["milk"])
    monkeypatch.setattr(replies, "classify", lambda reply, amount, summary: {"Yes": replies.Reading("approve")}.get(reply, replies.Reading("unclear")))
    from agent import main

    brief = TaskBrief("t", "purchase", [{"name": "milk", "qty": 1}], shop, "9000000001", "after_approval", "buy")
    monkeypatch.setenv("OZYN_HEADLESS", "1")
    monkeypatch.setattr(main, "plan", lambda message, profile, shop_url: brief)
    monkeypatch.setattr(browser_agent.llm, "create", shopper)
    user = FakeUser({"approval_replies": ["Yes"]}, shop)
    assert main.run("Order 1 L milk", user, shop).status == "paid"
