"""A stand-in for the model that only knows FreshCart: picks the next tool from the page the agent shows it.

It lives in tests and never ships with the agent.
"""

import re


class ScriptedShopper:
    """Plays the model's part for FreshCart only: picks the next tool from the page the agent shows it."""

    def __init__(self, products, cheat_pay_first=False):
        self.products = products
        self.cheat_pay_first = cheat_pay_first
        self.approved = None
        self.sent_pay_otp = False
        self.code_pending = False  # the site sent a code that fill_otp has not used yet
        self.told_paid = False
        self.tool_names = set()
        self.systems = []
        self.tool_history = []  # the tool names offered at each call
        self.calls = []
        self.views = []

    def __call__(self, system, messages, tools=None, tool_choice=None, **_):
        last = messages[-1]["content"]
        view = last if isinstance(last, str) else last[-1]["content"]
        self.views.append(view)
        if "APPROVED:" in view:
            self.approved = int(re.search(r"paying ₹(\d+)", view).group(1))
        self.tool_names = {tool["name"] for tool in tools or []}
        self.tool_history.append(self.tool_names)
        self.systems.append(system)
        name, args = self.decide(view)
        self.calls.append((name, args))
        return {"content": [{"type": "tool_use", "id": f"t{len(self.calls)}", "name": name, "input": args}]}

    def fill_otp(self, ref):
        new_code_sent, self.code_pending = self.code_pending, False
        return "fill_otp", {"ref": ref, "new_code_sent": new_code_sent}

    def decide(self, view):
        page = view.split("Current page:\n")[-1]
        url = re.search(r"URL: (\S+)", page).group(1)
        elements = re.findall(r"^\[(\d+)\] (.*)$", page, re.M)

        def ref(pattern):
            return next(int(n) for n, line in elements if re.search(pattern, line))

        if "restart_purchase" in self.tool_names and "Not Found" in page:  # resuming, and the order is gone
            return "restart_purchase", {}
        cart = int(re.search(r"Cart \((\d+)\)", page).group(1))
        if "/payment/" in url:
            if re.search(r"Order \w+: paid", page):  # resuming, and the order was paid already
                if self.told_paid:
                    return "finish", {"status": "answered", "note": "done"}
                self.told_paid = True
                return "tell_user", {"text": "Your order is already placed and paid."}
            total = int(re.search(r"Scan to pay ₹(\d+)", page).group(1))
            return "send_payment_qr", {"ref": ref(r"id=upi-qr"), "total_inr": total}
        if "total changed" in page or "gateway error" in page or "OTP needed" in page:
            return "goto", {"url": "/checkout"}
        if "/login" in url:
            if re.search(r'name=phone[^\n]*value=""', page):
                return "fill", {"ref": ref(r"name=phone"), "text": "9000000001"}
            self.code_pending = True
            return "click", {"ref": ref(r'"Send OTP"')}
        if "/verify" in url:
            if re.search(r'name=otp[^\n]*value=""', page):
                return self.fill_otp(ref(r"name=otp"))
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
                self.code_pending = True
                return "click", {"ref": ref(r'href=/pay/otp')}
            if "fresh OTP" in page and re.search(r'name=otp[^\n]*value=""', page):
                return self.fill_otp(ref(r"name=otp"))
            return "pay", {"ref": ref(r"id=pay-button"), "total_inr": total}
        if cart < len(self.products):
            wanted = self.products[cart]
            if f"q={wanted}" not in url:
                return "goto", {"url": f"/?q={wanted}"}
            return "click", {"ref": ref(rf'"Add to cart".*in: [^)]*{wanted.title()}')}
        return "goto", {"url": "/checkout"}
