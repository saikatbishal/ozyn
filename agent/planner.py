"""The planner: turns the user's chat message into a TaskBrief with a model, not with keywords."""

import uuid

from agent import llm
from agent.contract import BRIEF_SCHEMA, TaskBrief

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


def plan(message, profile, store_url):
    filled = llm.structured(
        SYSTEM,
        f"User's message: {message!r}",
        name="write_task_brief",
        description="Record the task brief for the browser agent.",
        schema=BRIEF_SCHEMA,
    )
    return TaskBrief(
        task_id=uuid.uuid4().hex[:10],
        intent=filled["intent"],
        items=filled.get("items") or [],
        store_url=store_url,
        user_phone=profile.get("phone", ""),
        payment_mode=filled["payment_mode"],
        goal=filled.get("goal") or message,
        max_total_inr=filled.get("max_total_inr"),
    )
