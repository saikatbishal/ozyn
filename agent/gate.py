"""The payment gate: plain code that decides whether a click on Pay may happen.

The model can reason however it likes; it cannot pay unless this gate says yes.
"""


class GateClosed(Exception):
    """Raised when something tries to pay without a matching approval."""


class PaymentGate:
    def __init__(self, payment_mode):
        self.payment_mode = payment_mode
        self.approved_total = None  # the one total the user said yes to, as an int
        self.answers = {}  # total -> final kind of the user's answer for that total
        self.paid = False  # set once the payment QR went out: this run never pays a second time
        self.qr_only_total = None  # a resumed run: the order for this total exists; only its QR may go out

    @property
    def may_pay(self):
        return self.payment_mode == "after_approval"

    def approve(self, total):
        if not self.may_pay:
            raise GateClosed("this task may never pay")
        self.approved_total = int(total)
        self.answers[int(total)] = "approve"

    def start_seeking(self, total):
        """Called when the user is about to be asked about this total: an approval of a different total ends here,
        whatever the answer to the new question turns out to be."""
        if self.approved_total is not None and self.approved_total != int(total):
            self.approved_total = None

    def mark_paid(self):
        self.paid = True

    def refuse(self, total, kind):
        self.answers[int(total)] = kind
        if self.approved_total == int(total):
            self.approved_total = None

    def already_answered(self, total):
        """The final answer for this exact total, if the user gave one. We never ask twice for one total."""
        return self.answers.get(int(total))

    def allow_qr_only(self, total):
        """The user approved this total in an earlier run and its order already exists: send_payment_qr for exactly
        this total is allowed without a new approval. Nothing else is: check_pay stays closed."""
        if not self.may_pay:
            raise GateClosed("this task may never pay")
        self.qr_only_total = int(total)

    def clear_qr_only(self):
        self.qr_only_total = None

    def check_qr(self, total):
        """Whether the payment QR for this total may be sent: after a normal approval, or as the resumed order's."""
        if self.qr_only_total is None:
            return self.check_pay(total)
        if self.paid:
            raise GateClosed("this run has already paid")
        if int(total) != self.qr_only_total:
            raise GateClosed(f"the earlier order is for ₹{self.qr_only_total}, not ₹{total}")

    def check_pay(self, total):
        if not self.may_pay:
            raise GateClosed("this task may never pay")
        if self.paid:
            raise GateClosed("this run has already paid")
        if self.approved_total is None:
            raise GateClosed("the user has not approved a total yet; call request_approval first")
        if int(total) != self.approved_total:
            raise GateClosed(
                f"the user approved ₹{self.approved_total}, not ₹{total}; "
                f"call request_approval with the new total"
            )
