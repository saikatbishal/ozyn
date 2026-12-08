"""Your agent starts here. Keep `run`'s signature: the eval runner calls it."""

import os
import sys
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.browser_agent import BrowserAgent  # noqa: E402
from agent.config import settings  # noqa: E402
from agent.contract import RunResult  # noqa: E402
from agent.journal import Journal  # noqa: E402
from agent.llm import LLMError  # noqa: E402
from agent.planner import plan  # noqa: E402
from agent.trace import Trace  # noqa: E402
from chat import SHOP_URL, TerminalChat  # noqa: E402


PICKING_UP = "My last attempt stopped after your order was placed. I'm picking it up from there."
CANT_TELL = ("My last attempt stopped right at the payment step, so I can't tell if that order went through. "
             "I'll start again and ask before paying.")
NOT_CHARGED = "My last attempt stopped before paying, so nothing was charged. I'll start again."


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
    journal = _begin(brief, message, chat)  # before the trace's brief, so that the brief shows a resume
    trace = Trace.start(brief.task_id)
    try:
        trace.brief(brief.to_dict())
    except Exception:
        pass
    status = "interrupted"  # what a run that Ctrl-C or SystemExit cut short is closed with
    try:
        result = _browse(brief, chat, trace, journal)
        status = result.status
        return _traced(trace, result)
    finally:
        if journal is not None:
            journal.close(status)  # a killed process never gets here: that is how the next run knows


def _begin(brief, message, chat):
    """Opens the journal of a purchase that may pay, recovers from an unfinished earlier attempt, and starts this one.

    Returns the journal, or None for a lookup (which never touches it). Never raises.
    """
    if not brief.may_pay:
        return None
    try:
        journal = Journal.open(Path(settings().runs_dir) / "journal", brief.user_phone, brief.store_url, message)
        earlier = journal.unfinished()
        order_url, total = (earlier.order_url, earlier.approved_total) if earlier else (None, None)
        if order_url and (total is None or not _same_site(order_url, brief.store_url)):
            order_url = None  # not an order page of this shop that we can check: treat it as unknown
        if earlier is None:
            text = None
        elif order_url:
            text = PICKING_UP
        elif earlier.pay_clicked:
            text = CANT_TELL
        elif earlier.approved_total is not None:
            text = NOT_CHARGED
        else:
            text = None
        if text:
            try:
                chat.say(text)
            except Exception:
                pass
        if order_url:
            brief.resume = {"order_url": order_url, "total_inr": total, "qr_sent": earlier.qr_sent}
        journal.started(brief.task_id)
        # If this attempt dies too, the next one must still know what the earlier one left.
        if order_url:
            journal.order_page(order_url, total)
            if earlier.qr_sent:
                journal.qr_sent(total)
        elif earlier is not None and earlier.pay_clicked:
            journal.pay_clicked(earlier.approved_total)
        return journal
    except Exception:
        return None


def _same_site(url, store_url):
    try:
        a, b = urlparse(url), urlparse(store_url)
        return (a.scheme, a.netloc) == (b.scheme, b.netloc)
    except Exception:
        return False


def _traced(trace, result):
    """Writes the result to the trace; a failed run also says where its trace is. Never raises."""
    try:
        if result.status == "failed" and trace.path:
            result.note = f"{result.note} | trace: {trace.path}" if result.note else f"trace: {trace.path}"
        trace.result(asdict(result))
    except Exception:
        pass
    return result


def _browse(brief, chat, trace=None, journal=None):
    """Runs the browser agent. Anything unexpected ends the run with a failed result; this never raises."""
    agent = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=settings().headless)
            try:
                context = browser.new_context()  # a fresh context per run: no cookies, cart or sign-in carried over
                # Belt and braces: even if something tried, the agent's browser cannot reach the test-only endpoints.
                context.route("**/mock/**", lambda route: route.abort())
                agent = BrowserAgent(brief, context.new_page(), chat, trace=trace, journal=journal)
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
