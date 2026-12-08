"""The contract between the planner and the browser agent (question 1 of the design note).

The planner sends a TaskBrief. The browser agent sends back a RunResult.
Whether a run may pay is decided by one typed field, `payment_mode`, never by the wording of a brief.
"""

from dataclasses import asdict, dataclass, field
from typing import Literal, Optional, get_args

Intent = Literal["lookup", "purchase"]
PaymentMode = Literal["never", "after_approval"]
RunStatus = Literal["paid", "declined", "no_answer", "not_found", "answered", "failed"]


@dataclass
class Item:
    name: str  # in the user's words, e.g. "milk, 1 L"
    qty: int = 1


@dataclass
class TaskBrief:
    task_id: str
    intent: Intent
    items: list[Item]
    store_url: str
    user_phone: str
    payment_mode: PaymentMode
    goal: str  # one plain sentence for the browser agent, e.g. "Find the price of 1 L milk"
    max_total_inr: Optional[int] = None  # a ceiling the user gave in their first message, if any
    resume: Optional[dict] = None  # {"order_url", "total_inr", "qr_sent"}: an earlier run left this order; set by main

    def __post_init__(self):
        if self.intent not in get_args(Intent):
            raise ValueError(f"intent must be one of {get_args(Intent)}, got {self.intent!r}")
        if self.payment_mode not in get_args(PaymentMode):
            raise ValueError(f"payment_mode must be one of {get_args(PaymentMode)}, got {self.payment_mode!r}")
        self.items = [i if isinstance(i, Item) else Item(**i) for i in self.items]
        for item in self.items:
            if item.qty < 1:
                raise ValueError(f"qty must be at least 1, got {item.qty} for {item.name!r}")
        # A lookup can never pay, whatever else the planner wrote.
        if self.intent == "lookup":
            self.payment_mode = "never"

    @property
    def may_pay(self) -> bool:
        return self.payment_mode == "after_approval"

    def to_dict(self):
        data = asdict(self)
        if data["resume"] is None:
            del data["resume"]  # a first-time run's brief reads as it always did
        return data


@dataclass
class ApprovalRecord:
    amount_inr: int
    reply: Optional[str]  # None: the user did not answer in time
    kind: str  # approve | decline | question | conditional | change | unclear | no_answer


@dataclass
class RunResult:
    task_id: str
    status: RunStatus
    total_inr: Optional[int] = None
    approvals: list[ApprovalRecord] = field(default_factory=list)
    otps_used: int = 0
    answer_text: Optional[str] = None
    note: Optional[str] = None


# JSON schema the planner model fills in (everything but task_id, store_url and user_phone,
# which come from the run request, not from the model).
BRIEF_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {
            "type": "string",
            "enum": ["lookup", "purchase"],
            "description": "purchase: the user wants the items bought. lookup: they want information "
            "(price, availability) and nothing bought.",
        },
        "payment_mode": {
            "type": "string",
            "enum": ["never", "after_approval"],
            "description": "after_approval: pay once the user approves the exact total. never: this task must not pay.",
        },
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "product in plain words, with size if given"},
                    "qty": {"type": "integer", "minimum": 1},
                },
                "required": ["name", "qty"],
            },
        },
        "goal": {"type": "string", "description": "one sentence telling the browser agent what to achieve"},
        "max_total_inr": {
            "type": ["integer", "null"],
            "description": "a spending ceiling the user stated in the message, else null",
        },
    },
    "required": ["intent", "payment_mode", "items", "goal", "max_total_inr"],
}
