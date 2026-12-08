"""agent.main.run end to end: it starts its own Chromium, and never raises.

Kept apart from the tests that use the shared `page` fixture: two sync Playwright sessions cannot overlap.
"""

import pytest
import requests
from playwright.sync_api import sync_playwright

from agent import browser_agent, llm, replies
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


def test_main_run_words_a_model_failure_differently(shop, monkeypatch):
    def create(*args, **kwargs):
        raise llm.LLMError("the model is down")

    result, user = run_main(shop, monkeypatch, create)
    assert result.status == "failed" and "LLMError" in result.note
    assert len(user.messages) == 1 and "lost my connection" in user.messages[0] and "Nothing was paid" in user.messages[0]


def test_main_run_survives_a_plan_failure_even_if_the_chat_is_broken(shop, monkeypatch):
    from agent import main

    def broken_plan(message, profile, shop_url):
        raise llm.LLMError("no plan")

    class BrokenChat(FakeUser):
        def say(self, text):
            raise OSError("chat is gone")

    monkeypatch.setattr(main, "plan", broken_plan)
    result = main.run("Order 1 L milk", BrokenChat({}, shop), shop)
    assert result.status == "failed" and result.task_id == "none"


def test_main_run_says_so_when_the_plan_fails(shop, monkeypatch):
    from agent import main

    def broken_plan(message, profile, shop_url):
        raise llm.LLMError("no plan")

    monkeypatch.setattr(main, "plan", broken_plan)
    user = FakeUser({}, shop)
    assert main.run("Order 1 L milk", user, shop).status == "failed"
    assert len(user.messages) == 1 and "Nothing was bought" in user.messages[0]


class _Proxy:
    """Hands every attribute to the real object, except the ones a test overrides."""

    def __init__(self, real, **overrides):
        self._real, self._overrides = real, overrides

    def __getattr__(self, name):
        return self._overrides[name] if name in self._overrides else getattr(self._real, name)


class _PlaywrightWith:
    """A stand-in for sync_playwright() whose Chromium launch, or its browser's close, fails."""

    def __init__(self, launch_error=None, close_error=None):
        self.launch_error, self.close_error = launch_error, close_error

    def __call__(self):
        return self

    def __enter__(self):
        self._manager = sync_playwright()
        playwright = self._manager.__enter__()
        outer = self

        def launch(*args, **kwargs):
            if outer.launch_error:
                raise outer.launch_error
            browser = playwright.chromium.launch(*args, **kwargs)

            def close():
                browser.close()
                raise outer.close_error

            return _Proxy(browser, close=close) if outer.close_error else browser

        return _Proxy(playwright, chromium=_Proxy(playwright.chromium, launch=launch))

    def __exit__(self, *exc):
        return self._manager.__exit__(*exc)


def test_main_run_survives_a_browser_that_will_not_start(shop, monkeypatch):
    from agent import main

    monkeypatch.setattr(main, "sync_playwright", _PlaywrightWith(launch_error=OSError("no chromium")))
    result, user = run_main(shop, monkeypatch, lambda *a, **k: pytest.fail("the model must not be called"))
    assert result.status == "failed" and "OSError: no chromium" in result.note
    assert len(user.messages) == 1 and "Nothing was paid" in user.messages[0]
    assert requests.get(f"{shop}/mock/orders").json() == []


def test_a_failure_while_closing_after_the_run_ended_keeps_the_outcome(shop, monkeypatch):
    from agent import main

    shopper = ScriptedShopper(["milk"])
    monkeypatch.setattr(replies, "classify", lambda reply, amount, summary: {"Yes": replies.Reading("approve")}.get(reply, replies.Reading("unclear")))
    brief = TaskBrief("t", "purchase", [{"name": "milk", "qty": 1}], shop, "9000000001", "after_approval", "buy")
    monkeypatch.setenv("OZYN_HEADLESS", "1")
    monkeypatch.setattr(main, "plan", lambda message, profile, shop_url: brief)
    monkeypatch.setattr(browser_agent.llm, "create", shopper)
    monkeypatch.setattr(main, "sync_playwright", _PlaywrightWith(close_error=RuntimeError("browser crashed on close")))
    user = FakeUser({"approval_replies": ["Yes"]}, shop)
    result = main.run("Order 1 L milk", user, shop)
    assert result.status == "paid" and result.total_inr == 93
    assert "RuntimeError: browser crashed on close" in result.note
    assert not any("went wrong" in m for m in user.messages)  # the user already heard how it ended
    assert [(o["total"]) for o in requests.get(f"{shop}/mock/orders").json()] == [93]
