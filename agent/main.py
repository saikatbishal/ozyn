"""Your agent starts here. Keep `run`'s signature: the eval runner calls it."""

import os
import sys
from dataclasses import asdict
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.browser_agent import BrowserAgent  # noqa: E402
from agent.config import settings  # noqa: E402
from agent.contract import RunResult  # noqa: E402
from agent.llm import LLMError  # noqa: E402
from agent.planner import plan  # noqa: E402
from agent.trace import Trace  # noqa: E402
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
    except Exception:  # LLMError or anything unexpected; Ctrl-C still stops the program
        try:
            chat.say("Sorry, I couldn't work out that request right now. Nothing was bought.")
        except Exception:
            pass
        return _traced(Trace.start("none"), RunResult("none", "failed"))
    trace = Trace.start(brief.task_id)
    try:
        trace.brief(brief.to_dict())
    except Exception:
        pass
    return _traced(trace, _browse(brief, chat, trace))


def _traced(trace, result):
    """Writes the result to the trace; a failed run also says where its trace is. Never raises."""
    try:
        if result.status == "failed" and trace.path:
            result.note = f"{result.note} | trace: {trace.path}" if result.note else f"trace: {trace.path}"
        trace.result(asdict(result))
    except Exception:
        pass
    return result


def _browse(brief, chat, trace=None):
    """Runs the browser agent. Anything unexpected ends the run with a failed result; this never raises."""
    agent = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=settings().headless)
            try:
                context = browser.new_context()  # a fresh context per run: no cookies, cart or sign-in carried over
                # Belt and braces: even if something tried, the agent's browser cannot reach the test-only endpoints.
                context.route("**/mock/**", lambda route: route.abort())
                agent = BrowserAgent(brief, context.new_page(), chat, trace=trace)
                return agent.run()
            finally:
                browser.close()
    except Exception as error:  # not BaseException: Ctrl-C and SystemExit still stop the program
        if isinstance(error, LLMError):
            text = "Sorry, I lost my connection partway through. Nothing was paid."
        else:
            text = "Sorry, something went wrong on the shop's site. Nothing was paid."
        note = f"{type(error).__name__}: {str(error)[:300]}"
        result = agent.result if agent is not None else RunResult(brief.task_id, "failed")
        result.note = note
        if agent is not None and agent.ended:
            return result  # the run had already finished and told the user; keep its outcome
        result.status = "failed"
        try:
            chat.say(text)
        except Exception:
            pass
        return result


if __name__ == "__main__":
    os.environ.setdefault("OZYN_HEADLESS", "0")  # run by hand: show the window (evals and tests stay headless)
    terminal = TerminalChat()
    run(terminal.ask("Hi! What can I do for you?"), terminal, SHOP_URL)
