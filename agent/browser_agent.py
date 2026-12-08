"""The browser agent: a model drives Chromium step by step; code owns approval and payment.

Each step the model sees the current page (agent/browser.py) and calls one tool. Navigation tools are free.
Payment tools go through the PaymentGate and the ApprovalDesk, and only exist when the brief may pay.
Approval is a tool that returns inside this run, so a yes is followed by paying in the same browser.
"""

import json
import re
import time
from urllib.parse import urljoin, urlparse

from agent import llm
from agent.approval import APPROVED, NO_ANSWER, OVER_LIMIT, ApprovalDesk
from agent.browser import control_texts, locate, looks_like_pay_control, observe
from agent.config import settings
from agent.contract import RunResult
from agent.gate import GateClosed, PaymentGate
from agent.trace import Trace

RESTART_TEXT = "I couldn't find that earlier order, so I'm starting again."
OMITTED = "(older page view omitted)"
NUDGE = "Call one of the tools."
SKIPPED = "SKIPPED: only one tool runs per turn, and this was not the first. Call it again if you still need it."
STUCK_NOTE = "STUCK: that did not change anything; try something else."
STUCK_AFTER = 3  # the same call this many times in a row on an unchanged page gets the STUCK note
QR_TAGS = {"svg", "img", "canvas"}
STUCK_END = 6  # and this many ends the run
# Going back to a page already seen, unchanged, is a loop too even when the steps in between differ (searching
# "spice", then "masala", then "spice" again). Arrivals at one unchanged page: this many get REVISIT_NOTE...
REVISIT_AFTER = 3
REVISIT_END = 6  # ...and this many end the run
REVISIT_NOTE = ("REVISIT: you have come back to this same unchanged page {count} times; it will not show anything "
                "new. Try something different, or finish if what you need is not here.")
GIST_CHARS = 200  # of an older page's text kept in the history, so the model remembers what it already saw
MAX_OTP_REQUESTS = 4  # asks of the user per run
CODE_REUSE_SECONDS = 90  # a code this young is typed again without asking


def _tool(name, description, properties, required=None):
    return {
        "name": name,
        "description": description,
        "input_schema": {"type": "object", "properties": properties, "required": required or list(properties)},
    }


REF = {"type": "integer", "description": "the element's number from the latest element list"}
TOTAL = {"type": "integer", "description": "the exact total in whole rupees, as shown on the page"}

NAV_TOOLS = [
    _tool("goto", "Open a page of the shop. A path like /cart or a full URL on the same site.", {"url": {"type": "string"}}),
    _tool("click", "Click an element. Cannot click a pay button: use pay for that.", {"ref": REF}),
    _tool("fill", "Type text into an input, replacing what is there.", {"ref": REF, "text": {"type": "string"}}),
    _tool(
        "fill_otp",
        "Type the one-time code the user gives you into a code input (never into the phone number input). Use it "
        "once a code has been sent: the site says so, or you just used its send-code link or button. The page may "
        "look exactly the same after a send-code link, and the code was still sent: do not click the link again, "
        "use this tool. The user gives one code per code the site sends; to try the same code again (for example "
        "after a payment error with the total unchanged) set new_code_sent to false and the code you already have "
        "is typed again.",
        {"ref": REF, "new_code_sent": {"type": "boolean",
                                       "description": "true if the site sent a new code since you last used fill_otp; "
                                                      "false to type the code you already have again"}},
    ),
    _tool("tell_user", "Send the user a chat message that needs no answer, e.g. the answer to a lookup.", {"text": {"type": "string"}}),
    _tool(
        "finish",
        "End the task when it is done or cannot be done.",
        {
            "status": {"type": "string", "enum": ["answered", "not_found", "failed"]},
            "note": {"type": "string", "description": "one line for the user on how it ended"},
        },
    ),
]

RESTART_TOOL = _tool(
    "restart_purchase",
    "Only while resuming an earlier order: use it when the page does not show that order (not found). It tells the "
    "user, opens the shop's home page, and from then on the purchase is a normal one that needs a new approval.",
    {},
)

PAY_TOOLS = [
    _tool(
        "request_approval",
        "At the payment step, ask the user to approve paying the exact total on the page. The total is the final "
        "amount to pay (delivery and fees included), not the amount of one line. This waits for their answer and "
        "returns it here, in this same run. It is not the end of the task: on approval, go on and pay.",
        {"total_inr": TOTAL, "summary": {"type": "string", "description": "one line: items, quantities, delivery, total"}},
    ),
    _tool("pay", "Click the site's pay button. Works only for the exact total the user approved.", {"ref": REF, "total_inr": TOTAL}),
    _tool(
        "send_payment_qr",
        "Send the user the payment QR code shown after paying. Ends the task.",
        {"ref": {"type": "integer", "description": "the QR code element's number"}, "total_inr": TOTAL},
    ),
]

SYSTEM = """You operate a grocery shop's website in a real browser for a user, following a task brief.
Each turn you get the current page: its URL, visible text and numbered elements. Call one tool per turn.

Always:
- Stay on the shop's site. If the site asks for a phone number, type the one in the brief exactly as it is
  written there. Never type a code into the phone input.
- When searching, use short product words (one or two words, not the whole phrase). If a search finds nothing,
  try a second, shorter search (or look at the full product list) before deciding an item is not sold.
- If the site signs you out, sign in again; your cart is kept.
- Each code the site sends is one request to the user. Have the site send a code only when you need one. On a
  page with a "send code" link and a code input, click the link once, then use fill_otp with new_code_sent true,
  even though the page looks the same afterwards. Never click a send-code link twice in a row.
- After any payment error, when the payment page asks for the code again, enter the same code with fill_otp and
  new_code_sent false; do not send another. A code stays valid for a short while, whatever the total. Send another
  code only when the site says the code was wrong or expired. (A changed total still needs a new
  request_approval before you pay.)

Lookups (payment_mode "never"): find what was asked, then tell_user the answer: the item price exactly as the site
shows it, in rupees. Mention a delivery fee only as extra information, and only if you have already seen it. Then
finish with "answered". Do not sign in or add to the cart to find a fee; sign in only if what was asked is shown
nowhere else, and if you cannot see something, say so. You have no way to pay, and must not try.

Purchases the user does not want paid yet (intent "purchase", payment_mode "never"): put the items in the cart, go as
far as the payment summary if no sign-in is needed (do not sign in just for this), tell_user the exact total with
delivery, and finish with "answered". You have no way to pay, and must never pay.

Purchases (payment_mode "after_approval"):
1. Find each item in the brief. If an item is not sold, do not substitute: tell_user and finish "not_found".
2. Put exactly the brief's items and quantities in the cart. Check the cart and fix it if needed.
3. Go to checkout and read the exact total on the payment summary, delivery and fees included.
4. Call request_approval with that exact total (the final amount to pay, not the amount of one line) and a
   one-line summary. Its answer comes back to you here. Approval is a step in the middle of the job, not the end.
5. When it says approved, pay in this same run with the pay tool. If the payment page asks for a code and you
   have not sent one since your last sign-in, use its send-code link once (the page may look the same
   afterwards; the code was still sent), then fill_otp with new_code_sent true, then pay.
6. If paying fails (an error page), go back to the payment page and pay again. If the total is unchanged the
   approval still holds and you must not ask again. If the total changed, read the new total and call
   request_approval with it.
7. When the page shows the payment QR code, call send_payment_qr with that element and the total.
Never call request_approval before you are on the payment summary with the final total."""


RESUMING = """Resuming (the brief has a "resume" entry): an earlier attempt already placed the order and stopped. You start on
that order's page. Do not search, add to the cart, request approval or pay. Read the page:
- If it shows the payment QR code for resume.total_inr and does not say the order is already paid, call
  send_payment_qr with that element and the total, which ends the task.
- If it says the order is already paid, tell_user that the order is already placed and paid, then finish "answered".
  Do not send the QR again.
- If it does not show that order (for example "not found"), call restart_purchase. It tells the user and opens the
  home page; after that, follow the Purchases steps above from step 1, as for a new purchase."""


class RunEnded(Exception):
    pass


class BrowserAgent:
    def __init__(self, brief, page, chat, now=time.monotonic, trace=None, journal=None):
        self.trace = trace or Trace(brief.task_id, ".", enabled=False)
        self.journal = journal  # the purchase journal, or None (lookups and unit tests)
        self.brief = brief
        self.now = now  # seconds; a test can replace it
        self.page = page
        self.chat = chat
        self.gate = PaymentGate(brief.payment_mode)
        self.desk = ApprovalDesk(chat, self.gate, brief.max_total_inr)
        if brief.resume:  # the order exists already: its QR may go out without a new approval, and nothing else may
            self.gate.allow_qr_only(brief.resume["total_inr"])
        self.result = RunResult(brief.task_id, "failed")
        self.told_user = False
        self.ended = False
        self._code = None  # the last code the user gave, and when we got it
        self._code_at = None
        self._otp_requests = 0
        self._last_call = None  # (tool, arguments, page url and text) of the previous step
        self._repeats = 0
        self._arrivals = {}  # page (url and text) -> how many steps arrived at it from a different page
        parts = urlparse(brief.store_url)
        self.origin = f"{parts.scheme}://{parts.netloc}"

    @property
    def tools(self):
        return NAV_TOOLS + (PAY_TOOLS if self.brief.may_pay else []) + ([RESTART_TOOL] if self.brief.resume else [])

    # The loop ---------------------------------------------------------------------------------

    def run(self):
        try:
            self._open_first_page()
            brief = json.dumps(self.brief.to_dict(), ensure_ascii=False)
            messages = [{"role": "user", "content": f"Task brief:\n{brief}\n\nCurrent page:\n{self._view()}"}]
            for _ in range(settings().max_steps):
                response = llm.create(
                    self._system(), _trimmed(messages), tools=self.tools,
                    tool_choice={"type": "auto", "disable_parallel_tool_use": True}, max_tokens=1000,
                )
                # Thinking blocks are bound to the exact history before them, and _trimmed rewrites that history,
                # so they are not kept: sent back, they would be rejected as belonging to another conversation.
                content = [block for block in response.get("content") or []
                           if block.get("type") not in ("thinking", "redacted_thinking")]
                calls = [block for block in content if block.get("type") == "tool_use"]
                if not calls:  # no action: keep what came back (if anything) and ask for one tool call
                    if content:
                        messages.append({"role": "assistant", "content": content})
                    _add_user_text(messages, f"{NUDGE}\n\nCurrent page:\n{self._view()}")
                    continue
                messages.append({"role": "assistant", "content": content})
                results = []
                for index, block in enumerate(calls):
                    if index:  # only the first runs, because the page changes under the others' refs
                        results.append({"type": "tool_result", "tool_use_id": block["id"], "content": SKIPPED})
                        continue
                    args = block.get("input") or {}
                    outcome = self._dispatch(block["name"], args)
                    view, page_key = self._look()
                    outcome = self._check_stuck(block["name"], args, page_key, outcome)
                    results.append({"type": "tool_result", "tool_use_id": block["id"],
                                    "content": f"{outcome}\n\nCurrent page:\n{view}"})
                messages.append({"role": "user", "content": results})
            self._end("failed", "I ran out of steps before finishing this on the shop's site, so nothing was paid.")
        except RunEnded:
            pass
        return self.result

    def _system(self):
        return SYSTEM + "\n\n" + RESUMING if self.brief.resume else SYSTEM

    def _view(self):
        return self._look()[0]

    def _look(self):
        """The page as the model sees it, and its url and text (to tell whether a step changed anything)."""
        try:
            view = observe(self.page)
            return view.render(), (view.url, view.text)
        except Exception as error:  # a page mid-navigation, a crashed tab
            text = f"(could not read the page: {error})"
            return text, (None, text)

    def _check_stuck(self, name, args, page_key, outcome):
        """Loops: the same call again and again on a page that does not change, or coming back to a page already
        seen unchanged. Warns, then gives up."""
        call = (name, json.dumps(args, sort_keys=True, default=str), page_key)
        arrived = self._last_call is None or self._last_call[2] != page_key
        self._repeats = self._repeats + 1 if call == self._last_call else 1
        self._last_call = call
        if self._repeats >= STUCK_END:
            self._end("failed", "I got stuck repeating the same step on the shop's site, so I stopped. "
                                "Nothing was paid.")
        if self._repeats >= STUCK_AFTER:
            return f"{STUCK_NOTE} {outcome}"
        if arrived:
            count = self._arrivals[page_key] = self._arrivals.get(page_key, 0) + 1
            if count >= REVISIT_END:
                self._end("failed", "I kept going back to the same pages on the shop's site without getting "
                                    "anywhere, so I stopped. Nothing was paid.")
            if count >= REVISIT_AFTER:
                return f"{REVISIT_NOTE.format(count=count)} {outcome}"
        return outcome

    def _dispatch(self, name, args):
        outcome = "(run ended)"
        try:
            outcome = self._run_tool(name, args)
            return outcome
        finally:
            self.trace.step(name, args, outcome, self._url())

    def _url(self):
        try:
            return self.page.url
        except Exception:
            return None

    def _run_tool(self, name, args):
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return f"ERROR: unknown tool {name}"
        try:
            return handler(**args)
        except RunEnded:
            raise
        except GateClosed as error:
            return f"REFUSED: {error}"
        except TypeError as error:
            return f"ERROR: bad arguments for {name}: {error}"
        except Exception as error:
            return f"ERROR: {type(error).__name__}: {str(error)[:300]}"

    def _end(self, status, message=None):
        self.result.status = status
        self.ended = True
        if message:
            self.chat.say(message)
        raise RunEnded()

    # Navigation tools -------------------------------------------------------------------------

    def _tool_goto(self, url):
        target = urljoin(self.page.url or self.brief.store_url, url)
        parts = urlparse(target)
        if f"{parts.scheme}://{parts.netloc}" != self.origin:
            return "REFUSED: stay on the shop's site"
        if parts.path.startswith("/mock"):
            return "REFUSED: that is not part of the shop"
        self.page.goto(target)
        return f"Opened {target}"

    def _tool_click(self, ref):
        if looks_like_pay_control(self.page, ref):
            return "REFUSED: that is a pay button; use the pay tool"
        locate(self.page, ref).click()
        self._settle()
        return f"Clicked [{ref}]"

    def _tool_fill(self, ref, text):
        locate(self.page, ref).fill(str(text))
        return f"Typed into [{ref}]"

    def _tool_fill_otp(self, ref, new_code_sent=True):
        reuse = new_code_sent is False and self._code and self.now() - self._code_at < CODE_REUSE_SECONDS
        if reuse:
            code = self._code  # the same code again (e.g. after a payment error): nothing new to ask the user
        else:
            if self._otp_requests >= MAX_OTP_REQUESTS:
                self._end("failed", "The shop kept asking for new codes, so I stopped. Nothing was paid.")
            self._otp_requests += 1
            code = self.chat.request_otp(self.brief.user_phone)
            self.result.otps_used += 1
            if not code:
                self._end("no_answer", "I didn't get the code, so I stopped there. Nothing was paid.")
            code = str(code).strip()
            self._code, self._code_at = code, self.now()
            self.trace.secret(code)  # the code and the user's reply to the request never reach the trace
        locate(self.page, ref).fill(code)
        return f"Typed the user's code into [{ref}]. Now submit it."

    def _tool_tell_user(self, text):
        self.chat.say(text)
        self.told_user = True
        self.result.answer_text = text
        return "Sent."

    def _tool_finish(self, status, note=""):
        if status == "answered" and not self.told_user and note:
            self.result.answer_text = note
        message = note if (note and not self.told_user) else None
        self._end(status, message)

    # Payment tools: only offered when the brief may pay, and checked here as well ---------------

    def _open_first_page(self):
        """The store's home page, or when resuming the saved order's page. If that page is not the order (it did not
        load, or shows no QR and not the saved total), code restarts at once: the model never sees it."""
        resume = self.brief.resume
        if not resume:
            self.page.goto(self.brief.store_url)
            return
        try:
            self.page.goto(resume["order_url"])
            there = self._is_qr_page(resume["total_inr"])
        except Exception:
            there = False
        if not there:
            self._restart()

    def _restart(self):
        """Leaves a resumed order: the purchase becomes a normal one that needs its own approval."""
        self.gate.clear_qr_only()
        self.brief.resume = None
        self._note("started", self.brief.task_id)  # a fresh attempt: the carried-over order is not this purchase's
        self.chat.say(RESTART_TEXT)
        for attempt in range(3):
            try:
                self.page.goto(self.brief.store_url)
                return
            except Exception:  # right after a failed load the browser may still be showing its error page, which can
                if attempt == 2:  # start a navigation of its own that cuts ours short: settle and go again
                    raise
                self._settle()

    def _tool_restart_purchase(self):
        if not self.brief.resume:
            return "REFUSED: there is no earlier order to leave; this is already a normal purchase."
        self._restart()
        return "Opened the shop's home page. Start the purchase from the beginning, as a normal purchase."

    def _tool_request_approval(self, total_inr, summary):
        if not self.gate.may_pay:
            raise GateClosed("this task may never pay")
        if self.brief.resume:
            raise GateClosed("an earlier order is being resumed: send its QR, or call restart_purchase")
        view = observe(self.page)
        if not _shows_amount(view.text, total_inr):
            return f"REFUSED: the page does not show ₹{total_inr}. Go to the payment summary and read the total."
        logged = len(self.desk.records)
        try:
            outcome = self.desk.seek(int(total_inr), summary, view.text)
        finally:
            for record in self.desk.records[logged:]:
                self.trace.approval(record.amount_inr, record.kind)
        self.result.approvals = list(self.desk.records)
        self.result.total_inr = int(total_inr)
        if outcome == APPROVED:
            self._note("approved", int(total_inr))
            return (f"APPROVED: the user approved paying ₹{total_inr}. Continue now, in this same run: pay "
                    f"(send and enter a fresh code first if the payment page asks for one).")
        if outcome == NO_ANSWER:
            self._end("no_answer", "I didn't hear back, so I haven't paid. Nothing was ordered.")
        if outcome == OVER_LIMIT:
            self._end("declined")  # the desk already told the user why
        self._end("declined", "OK, I haven't bought anything.")

    def _tool_pay(self, ref, total_inr):
        if self.brief.resume:
            raise GateClosed("an earlier order is being resumed: send its QR, or call restart_purchase")
        self.gate.check_pay(total_inr)
        if not _shows_amount(observe(self.page).text, total_inr):
            return f"REFUSED: the page does not show ₹{total_inr} any more. Read the total again."
        if not looks_like_pay_control(self.page, ref):
            return f"REFUSED: [{ref}] is not the site's pay button. Use the element that pays for the total."
        if not any(_shows_amount(t, total_inr) or t.strip() == str(int(total_inr)) for t in control_texts(self.page, ref)):
            return f"REFUSED: that is not the pay button for ₹{total_inr}. Find the one that pays the approved total."
        before = self._url()
        self._note("pay_clicked", int(total_inr))  # written before the click: a kill right after it is a known unknown
        locate(self.page, ref).click()
        self._settle()
        try:
            after = self._url()
            if after and after != before and self._is_qr_page(total_inr):
                self._note("order_page", after, int(total_inr))
        except Exception:
            pass  # the click happened; whatever went wrong reading the page is not this tool's failure
        return "Clicked pay. Read the page to see what happened."

    def _tool_send_payment_qr(self, ref, total_inr):
        self.gate.check_qr(total_inr)
        if self.brief.resume and self._url() != self.brief.resume["order_url"]:
            return "REFUSED: the earlier order's QR is on its own payment page, which this page is not."
        element = locate(self.page, ref)
        if element.evaluate("el => el.tagName.toLowerCase()") not in QR_TAGS:
            return f"REFUSED: [{ref}] is not the QR code image. Use the QR code element."
        if not _shows_amount(observe(self.page).text, total_inr):
            return f"REFUSED: the page does not show ₹{total_inr}, so this is not the payment page for it."
        png = element.screenshot()
        self.gate.mark_paid()  # the order exists once its QR does: this run must never pay again
        self.chat.send_payment_qr(png, int(total_inr))
        self._note("qr_sent", int(total_inr))
        self.result.total_inr = int(total_inr)
        self._end("paid", f"Done: paid ₹{total_inr}. Your order is placed.")

    def _is_qr_page(self, total_inr):
        """The page send_payment_qr would accept: a QR-like element and the approved total shown."""
        return self.page.locator(", ".join(sorted(QR_TAGS))).count() > 0 and _shows_amount(observe(self.page).text, total_inr)

    def _note(self, event, *args):
        """Writes a journal event. The journal never raises, and a run without one just skips this."""
        if self.journal is not None:
            getattr(self.journal, event)(*args)

    def _settle(self):
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=10_000)
        except Exception:
            pass


def _shows_amount(text, amount):
    return re.search(rf"(₹|Rs\.?|INR)\s*{int(amount)}(?!\d)", text or "") is not None


def _add_user_text(messages, text):
    """Adds a user turn that says `text`, merged into the last turn when that is already the user's."""
    block = {"type": "text", "text": text}
    last = messages[-1]
    if last["role"] != "user":
        messages.append({"role": "user", "content": [block]})
        return
    content = last["content"]
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    messages[-1] = {"role": "user", "content": list(content) + [block]}


def _without_page_view(content):
    """A tool result with its page view cut to the url and the start of the page's text."""
    outcome, _, view = content.partition("\n\nCurrent page:\n")
    url = re.search(r"^URL: (.*)$", view, re.M)
    text = view.partition("Page text:\n")[2].partition("\n\nElements:\n")[0]
    if len(text) > GIST_CHARS:
        text = text[:GIST_CHARS].rstrip() + "…"
    gist = f" It was {url.group(1)}, showing: {text}" if url and text else ""
    return f"{outcome}\n{OMITTED}{gist}"


def _trimmed(messages):
    """Keeps every action and result, but only the latest full page view, to keep each call small."""
    last = len(messages) - 1
    out = []
    for index, message in enumerate(messages):
        content = message["content"]
        if index != last and index != 0 and message["role"] == "user" and isinstance(content, list):
            content = [
                {**part, "content": _without_page_view(part["content"])}
                if part.get("type") == "tool_result" and isinstance(part.get("content"), str) else part
                for part in content
            ]
        out.append({"role": message["role"], "content": content})
    return out
