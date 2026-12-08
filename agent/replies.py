"""Reading the user's free-text reply to an approval request, with a model.

The model only labels the reply. What happens next is decided in agent/approval.py.
"""

from dataclasses import dataclass
from typing import Optional

from agent import llm

KINDS = ["approve", "decline", "question", "conditional", "change", "unclear"]

SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {
            "type": "string",
            "enum": KINDS,
            "description": (
                "approve: a clear yes to paying this total now. "
                "decline: no, not now, cancel, stop. "
                "question: they ask something before deciding. "
                "conditional: yes, but only if a condition holds (e.g. a price limit). "
                "change: they want something different (other items, other card, other address). "
                "unclear: none of these is clear."
            ),
        },
        "max_total_inr": {
            "type": ["integer", "null"],
            "description": (
                "for conditional: if the condition is a price limit, the highest total the user accepts, "
                "inclusive, in whole rupees ('below 500' -> 499, '500 or less' -> 500, 'up to 300' -> 300); else null"
            ),
        },
        "question": {"type": ["string", "null"], "description": "for question: their question in plain words; else null"},
        "change": {"type": ["string", "null"], "description": "for change: what they want changed; else null"},
    },
    "required": ["kind", "max_total_inr", "question", "change"],
}

SYSTEM = """You read a user's reply in a shopping chat. The assistant had asked them to approve paying an exact
total. Label the reply. Judge what the user means, not which words they used: "sounds good, please do it" is a yes,
"hmm not today" is a no, "yes but only up to 250" is conditional with a limit of 250. A yes that also asks a
question is a question. A reply that wants different items or a different address is a change.
Payment is always by a UPI QR code the user scans with any app or card they like, so a yes that only asks to
pay another way ("go ahead but use my other card") is approve, with that request put in `change`."""


@dataclass
class Reading:
    kind: str
    max_total_inr: Optional[int] = None
    question: Optional[str] = None
    change: Optional[str] = None


def classify(reply, amount_inr, summary):
    filled = llm.structured(
        SYSTEM,
        f"The assistant asked:\n{summary}\nTotal to pay: ₹{amount_inr}\n\nThe user replied: {reply!r}",
        name="label_reply",
        description="Record what the user's reply means.",
        schema=SCHEMA,
    )
    kind = filled.get("kind") if filled.get("kind") in KINDS else "unclear"
    limit = filled.get("max_total_inr")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        limit = None
    return Reading(kind, limit, filled.get("question"), filled.get("change"))


ANSWER_SYSTEM = """You are a shopping assistant in a chat. The user asked a question before approving a payment.
Answer it in one or two short sentences, using only the facts on the checkout page below. Quote the exact rupee
amounts on the page that your answer is about (for example the delivery fee and the total). If the page does not
say, say you can't see that on the page. Do not ask them to approve;
that is added after your answer."""


def answer_question(question, page_text, amount_inr):
    answer = llm.text(ANSWER_SYSTEM, f"Checkout page:\n{page_text[:3000]}\n\nTotal: ₹{amount_inr}\nQuestion: {question}")
    return answer or f"I can't see more detail on the page. The total is ₹{amount_inr}."
