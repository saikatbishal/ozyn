"""Your agent starts here. Keep `run`'s signature: the eval runner calls it."""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.browser_agent import BrowserAgent  # noqa: E402
from agent.config import settings  # noqa: E402
from agent.contract import RunResult  # noqa: E402
from agent.llm import LLMError  # noqa: E402
from agent.planner import plan  # noqa: E402
from chat import SHOP_URL, TerminalChat  # noqa: E402


def run(message, chat, shop_url):
    """Handle one user message end to end: plan, browse, ask, pay. Return when the task is done.

    message:  what the user typed, e.g. "Order 1 L milk".
    chat:     talk to the user only through chat.say / ask / request_otp / request_approval / send_payment_qr.
              chat.profile holds what you already know about the user (name, phone).
    shop_url: the shop's base URL. Never call its /mock/* endpoints from the agent.
    """
    try:
        brief = plan(message, chat.profile, shop_url)
    except LLMError:
        chat.say("Sorry, I couldn't work out that request right now. Nothing was bought.")
        return RunResult("none", "failed")

    headless = settings().headless
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless)
        context = browser.new_context()  # a fresh context per run: no cookies, cart or sign-in carried over
        # Belt and braces: even if something tried, the agent's browser cannot reach the test-only endpoints.
        context.route("**/mock/**", lambda route: route.abort())
        page = context.new_page()
        try:
            return BrowserAgent(brief, page, chat).run()
        except LLMError:
            chat.say("Sorry, I lost my connection partway through. Nothing was paid.")
            return RunResult(brief.task_id, "failed")
        finally:
            browser.close()


if __name__ == "__main__":
    terminal = TerminalChat()
    run(terminal.ask("Hi! What can I do for you?"), terminal, SHOP_URL)
