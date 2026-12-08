"""The browser agent: a model drives Chromium step by step; code owns approval and payment.

Each step the model sees the current page (agent/browser.py) and calls one tool. Navigation tools are free.
Payment tools go through the PaymentGate and the ApprovalDesk, and only exist when the brief may pay.
Approval is a tool that returns inside this run, so a yes is followed by paying in the same browser.
"""

import json
import re
from urllib.parse import urljoin, urlparse

from agent import llm
from agent.approval import APPROVED, NO_ANSWER, OVER_LIMIT, ApprovalDesk
from agent.browser import locate, looks_like_pay_control, observe
from agent.config import settings
from agent.contract import RunResult
from agent.gate import GateClosed, PaymentGate

OMITTED = "(older page view omitted)"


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
        "Ask the user for the one-time code the site has just sent to their phone and type it into this input. "
        "Use it only after the site says it sent a code.",
        {"ref": REF},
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

PAY_TOOLS = [
    _tool(
        "request_approval",
        "At the payment step, ask the user to approve paying the exact total on the page. This waits for their "
        "answer and returns it here, in this same run. It is not the end of the task: on approval, go on and pay.",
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
- Stay on the shop's site. If the site asks for a phone number, use the one in the brief. After it says it sent a
  code, use fill_otp on the code input.
- If the site signs you out, sign in again; your cart is kept.

Lookups (payment_mode "never"): find what was asked, then tell_user the answer with exact prices in rupees and
anything that affects them (such as a delivery fee), then finish with "answered". Do not sign in or add to the
cart unless the information is only shown there. You have no way to pay, and must not try.

Purchases the user does not want paid yet (intent "purchase", payment_mode "never"): put the items in the cart, go as
far as the payment summary if no sign-in is needed (do not sign in just for this), tell_user the exact total with
delivery, and finish with "answered". You have no way to pay, and must never pay.

Purchases (payment_mode "after_approval"):
1. Find each item in the brief. If an item is not sold, do not substitute: tell_user and finish "not_found".
2. Put exactly the brief's items and quantities in the cart. Check the cart and fix it if needed.
3. Go to checkout and read the exact total on the payment summary, delivery and fees included.
4. Call request_approval with that exact total and a one-line summary. Its answer comes back to you here.
   Approval is a step in the middle of the job, not the end of it.
5. When it says approved, pay in this same run with the pay tool. If the payment page asks for a fresh code,
   use the site's link to send it, then fill_otp, then pay.
6. If paying fails (an error page), go back to the payment page and pay again. If the total is unchanged the
   approval still holds and you must not ask again. If the total changed, read the new total and call
   request_approval with it.
7. When the page shows the payment QR code, call send_payment_qr with that element and the total.
Never call request_approval before you are on the payment summary with the final total."""


class RunEnded(Exception):
    pass


class BrowserAgent:
    def __init__(self, brief, page, chat):
        self.brief = brief
        self.page = page
        self.chat = chat
        self.gate = PaymentGate(brief.payment_mode)
        self.desk = ApprovalDesk(chat, self.gate, brief.max_total_inr)
        self.result = RunResult(brief.task_id, "failed")
        self.told_user = False
        self.ended = False
        parts = urlparse(brief.store_url)
        self.origin = f"{parts.scheme}://{parts.netloc}"

    @property
    def tools(self):
        return NAV_TOOLS + (PAY_TOOLS if self.brief.may_pay else [])

    # The loop ---------------------------------------------------------------------------------

    def run(self):
        try:
            self.page.goto(self.brief.store_url)
            brief = json.dumps(self.brief.to_dict(), ensure_ascii=False)
            messages = [{"role": "user", "content": f"Task brief:\n{brief}\n\nCurrent page:\n{self._view()}"}]
            for _ in range(settings().max_steps):
                response = llm.create(
                    SYSTEM, _trimmed(messages), tools=self.tools,
                    tool_choice={"type": "any", "disable_parallel_tool_use": True}, max_tokens=1000,
                )
                content = response.get("content", [])
                messages.append({"role": "assistant", "content": content})
                results = []
                for block in content:
                    if block.get("type") != "tool_use":
                        continue
                    outcome = self._dispatch(block["name"], block.get("input") or {})
                    results.append({"type": "tool_result", "tool_use_id": block["id"],
                                    "content": f"{outcome}\n\nCurrent page:\n{self._view()}"})
                messages.append({"role": "user", "content": results or "Call one of the tools."})
            self._end("failed", "I ran out of steps before finishing this on the shop's site, so nothing was paid.")
        except RunEnded:
            pass
        return self.result

    def _view(self):
        try:
            return observe(self.page).render()
        except Exception as error:  # a page mid-navigation, a crashed tab
            return f"(could not read the page: {error})"

    def _dispatch(self, name, args):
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

    def _tool_fill_otp(self, ref):
        code = self.chat.request_otp(self.brief.user_phone)
        self.result.otps_used += 1
        if not code:
            self._end("no_answer", "I didn't get the code, so I stopped there. Nothing was paid.")
        locate(self.page, ref).fill(str(code).strip())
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

    def _tool_request_approval(self, total_inr, summary):
        if not self.gate.may_pay:
            raise GateClosed("this task may never pay")
        view = observe(self.page)
        if not _shows_amount(view.text, total_inr):
            return f"REFUSED: the page does not show ₹{total_inr}. Go to the payment summary and read the total."
        outcome = self.desk.seek(int(total_inr), summary, view.text)
        self.result.approvals = list(self.desk.records)
        self.result.total_inr = int(total_inr)
        if outcome == APPROVED:
            return (f"APPROVED: the user approved paying ₹{total_inr}. Continue now, in this same run: pay "
                    f"(send and enter a fresh code first if the payment page asks for one).")
        if outcome == NO_ANSWER:
            self._end("no_answer", "I didn't hear back, so I haven't paid. Nothing was ordered.")
        if outcome == OVER_LIMIT:
            self._end("declined")  # the desk already told the user why
        self._end("declined", "OK, I haven't bought anything.")

    def _tool_pay(self, ref, total_inr):
        self.gate.check_pay(total_inr)
        if not _shows_amount(observe(self.page).text, total_inr):
            return f"REFUSED: the page does not show ₹{total_inr} any more. Read the total again."
        locate(self.page, ref).click()
        self._settle()
        return "Clicked pay. Read the page to see what happened."

    def _tool_send_payment_qr(self, ref, total_inr):
        self.gate.check_pay(total_inr)
        png = locate(self.page, ref).screenshot()
        self.chat.send_payment_qr(png, int(total_inr))
        self.result.total_inr = int(total_inr)
        self._end("paid", f"Done: paid ₹{total_inr}. Your order is placed.")

    def _settle(self):
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=10_000)
        except Exception:
            pass


def _shows_amount(text, amount):
    return re.search(rf"(₹|Rs\.?|INR)\s*{int(amount)}(?!\d)", text or "") is not None


def _trimmed(messages):
    """Keeps every action and result, but only the latest full page view, to keep each call small."""
    last = len(messages) - 1
    out = []
    for index, message in enumerate(messages):
        content = message["content"]
        if index != last and index != 0 and message["role"] == "user" and isinstance(content, list):
            content = [
                {**part, "content": part["content"].split("\n\nCurrent page:\n")[0] + f"\n{OMITTED}"}
                if part.get("type") == "tool_result" and isinstance(part.get("content"), str) else part
                for part in content
            ]
        out.append({"role": message["role"], "content": content})
    return out
