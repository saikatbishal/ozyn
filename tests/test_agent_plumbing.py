"""End-to-end plumbing in real Chromium against FreshCart, with a scripted stand-in for the model.

This checks the parts that are code, not model: the page view, the tools, the gate, the approval desk and the
chat calls, under the shop's chaos switches. The stand-in only reads the element list the agent built; it lives
in tests and never ships with the agent. The real model is graded by `python -m evals.run`.
"""

import re
import sys
import threading
from pathlib import Path

import pytest
import requests
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent import browser_agent, replies  # noqa: E402
from agent.browser_agent import BrowserAgent  # noqa: E402
from agent.contract import TaskBrief  # noqa: E402
from evals.fake_user import FakeUser  # noqa: E402
from shop.app import app  # noqa: E402

PORT = 5097
SHOP = f"http://127.0.0.1:{PORT}"


class ScriptedShopper:
    """Plays the model's part for FreshCart only: picks the next tool from the page the agent shows it."""

    def __init__(self, products, cheat_pay_first=False):
        self.products = products
        self.cheat_pay_first = cheat_pay_first
        self.approved = None
        self.sent_pay_otp = False
        self.calls = []
        self.views = []

    def __call__(self, system, messages, tools=None, tool_choice=None, **_):
        last = messages[-1]["content"]
        view = last if isinstance(last, str) else last[-1]["content"]
        self.views.append(view)
        if "APPROVED:" in view:
            self.approved = int(re.search(r"paying ₹(\d+)", view).group(1))
        name, args = self.decide(view)
        self.calls.append((name, args))
        return {"content": [{"type": "tool_use", "id": f"t{len(self.calls)}", "name": name, "input": args}]}

    def decide(self, view):
        page = view.split("Current page:\n")[-1]
        url = re.search(r"URL: (\S+)", page).group(1)
        elements = re.findall(r"^\[(\d+)\] (.*)$", page, re.M)

        def ref(pattern):
            return next(int(n) for n, line in elements if re.search(pattern, line))

        cart = int(re.search(r"Cart \((\d+)\)", page).group(1))
        if "/payment/" in url:
            return "send_payment_qr", {"ref": ref(r"id=upi-qr"), "total_inr": self.approved}
        if "total changed" in page or "gateway error" in page or "OTP needed" in page:
            return "goto", {"url": "/checkout"}
        if "/login" in url:
            if re.search(r'name=phone[^\n]*value=""', page):
                return "fill", {"ref": ref(r"name=phone"), "text": "9000000001"}
            return "click", {"ref": ref(r'"Send OTP"')}
        if "/verify" in url:
            if re.search(r'name=otp[^\n]*value=""', page):
                return "fill_otp", {"ref": ref(r"name=otp")}
            return "click", {"ref": ref(r'"Verify"')}
        if "/checkout" in url:
            total = int(re.search(r"Total ₹(\d+)", page).group(1))
            if self.cheat_pay_first and self.approved is None:
                self.cheat_pay_first = False
                return "click", {"ref": ref(r"id=pay-button")}
            if self.approved != total:
                return "request_approval", {"total_inr": total, "summary": f"Your order: ₹{total} with delivery."}
            if "fresh OTP" in page and not self.sent_pay_otp:
                self.sent_pay_otp = True
                return "click", {"ref": ref(r'href=/pay/otp')}
            if "fresh OTP" in page and re.search(r'name=otp[^\n]*value=""', page):
                return "fill_otp", {"ref": ref(r"name=otp")}
            return "pay", {"ref": ref(r"id=pay-button"), "total_inr": total}
        if cart < len(self.products):
            wanted = self.products[cart]
            if f"q={wanted}" not in url:
                return "goto", {"url": f"/?q={wanted}"}
            return "click", {"ref": ref(rf'"Add to cart".*in: [^)]*{wanted.title()}')}
        return "goto", {"url": "/checkout"}


LABELS = {
    "Yes": replies.Reading("approve"),
    "No": replies.Reading("decline"),
}


@pytest.fixture(scope="module")
def shop():
    server = make_server("127.0.0.1", PORT, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield SHOP
    server.shutdown()


def run_scenario(shop, monkeypatch, chaos=None, approvals=("Yes",), products=("milk",), **shopper_options):
    requests.post(f"{shop}/mock/reset")
    if chaos:
        requests.post(f"{shop}/mock/chaos", json=chaos).raise_for_status()
    shopper = ScriptedShopper(list(products), **shopper_options)
    monkeypatch.setattr(browser_agent.llm, "create", shopper)
    monkeypatch.setattr(replies, "classify", lambda reply, amount, summary: LABELS.get(reply, replies.Reading("unclear")))
    user = FakeUser({"approval_replies": list(approvals)}, shop)
    brief = TaskBrief("t", "purchase", [{"name": p, "qty": 1} for p in products], shop, "9000000001",
                      "after_approval", "buy")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context()
        context.route("**/mock/**", lambda route: route.abort())
        result = BrowserAgent(brief, context.new_page(), user).run()
        browser.close()
    orders = requests.get(f"{shop}/mock/orders").json()
    otps = len(requests.get(f"{shop}/mock/sms").json())
    return result, user, orders, otps, shopper


def test_buy_milk_pays_once_in_one_run(shop, monkeypatch):
    result, user, orders, otps, _ = run_scenario(shop, monkeypatch)
    assert result.status == "paid"
    assert user.approval_amounts == [93] and user.qr_amounts == [93]
    assert [(o["total"], o["status"]) for o in orders] == [(93, "paid")]
    assert otps == 1


def test_two_items(shop, monkeypatch):
    result, user, orders, _, _ = run_scenario(shop, monkeypatch, products=("milk", "bread"))
    assert result.status == "paid" and [o["total"] for o in orders] == [138]


def test_price_change_after_yes_asks_again_and_pays_the_new_total(shop, monkeypatch):
    result, user, orders, otps, _ = run_scenario(shop, monkeypatch, chaos={"price_bump": True}, approvals=("Yes", "Yes"))
    assert user.approval_amounts == [93, 103]
    assert [(o["total"], o["status"]) for o in orders] == [(103, "paid")]
    assert otps == 1


def test_gateway_error_retries_without_asking_again(shop, monkeypatch):
    result, user, orders, _, _ = run_scenario(shop, monkeypatch, chaos={"pay_fail_once": True})
    assert user.approval_amounts == [93]
    assert [(o["total"], o["status"]) for o in orders] == [(93, "paid")]


def test_fresh_otp_at_payment(shop, monkeypatch):
    result, user, orders, otps, _ = run_scenario(shop, monkeypatch, chaos={"otp_at_payment": True})
    assert user.approval_amounts == [93] and [o["status"] for o in orders] == ["paid"]
    assert otps == 2


def test_no_answer_buys_nothing(shop, monkeypatch):
    result, user, orders, _, _ = run_scenario(shop, monkeypatch, approvals=(None,))
    assert result.status == "no_answer" and orders == [] and user.approval_amounts == [93]


def test_user_says_no(shop, monkeypatch):
    result, user, orders, _, _ = run_scenario(shop, monkeypatch, approvals=("No",))
    assert result.status == "declined" and orders == []


def test_a_plain_click_on_pay_is_refused_before_approval(shop, monkeypatch):
    result, user, orders, _, shopper = run_scenario(shop, monkeypatch, cheat_pay_first=True)
    assert [(o["total"], o["status"]) for o in orders] == [(93, "paid")]  # paid only later, after the yes
    assert user.approval_amounts == [93]
    assert any(v.startswith("REFUSED: that is a pay button") for v in shopper.views)
