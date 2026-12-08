"""The planner: turns the user's chat message into a TaskBrief with a model, not with keywords."""

import uuid
from typing import get_args

from agent import llm
from agent.contract import BRIEF_SCHEMA, Intent, PaymentMode, TaskBrief

SYSTEM = """You are the planner of a personal shopping assistant. The user sent one chat message.
Write the task brief for a browser agent that will work the user's grocery shop.

- intent is "purchase" when the user wants the items bought or ordered. It is "lookup" when they want
  information only (a price, whether something is in stock), or when they say not to buy.
- payment_mode is "after_approval" for a purchase: the browser agent will show the user the exact total
  and pay only after a yes. It is "never" for a lookup, or whenever the user says not to pay yet.
- items: each product the user named, in plain words with any size or weight they gave, and its quantity
  (1 unless they said otherwise). Keep the user's words; do not invent brands.
- max_total_inr: a spending limit in rupees only if the user stated one in this message, else null.
- goal: one short sentence for the browser agent."""


def _clean_items(raw):
    """Keeps only items with a non-empty name; a qty that is not a real int of at least 1 becomes 1."""
    items = []
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        qty = entry.get("qty")
        if isinstance(qty, bool) or not isinstance(qty, int) or qty < 1:
            qty = 1
        items.append({"name": name.strip(), "qty": qty})
    return items


def _clean_limit(value):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def plan(message, profile, store_url):
    filled = llm.structured(
        SYSTEM,
        f"User's message: {message!r}",
        name="write_task_brief",
        description="Record the task brief for the browser agent.",
        schema=BRIEF_SCHEMA,
    )
    # The model's output is untrusted: anything unclear fails safe, to a lookup that never pays.
    intent = filled.get("intent")
    if intent not in get_args(Intent):
        intent = "lookup"
    payment_mode = filled.get("payment_mode")
    if payment_mode not in get_args(PaymentMode):
        payment_mode = "never"
    items = _clean_items(filled.get("items"))
    if intent == "purchase" and not items:
        intent, payment_mode = "lookup", "never"
    goal = filled.get("goal")
    if not isinstance(goal, str) or not goal.strip():
        goal = message
    return TaskBrief(
        task_id=uuid.uuid4().hex[:10],
        intent=intent,
        items=items,
        store_url=store_url,
        user_phone=profile.get("phone", ""),
        payment_mode=payment_mode,
        goal=goal,
        max_total_inr=_clean_limit(filled.get("max_total_inr")),
    )
