import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent import llm, planner
from agent.contract import BRIEF_SCHEMA

ROOT = Path(__file__).resolve().parents[1]
PROFILE = {"phone": "+91 90000 11111"}
URL = "http://shop.test"


def fake(monkeypatch, filled, seen=None):
    def structured(system, prompt, name, description, schema, model=None):
        if seen is not None:
            seen.update(prompt=prompt, schema=schema)
        return filled

    monkeypatch.setattr(planner.llm, "structured", structured)


def base(**changes):
    out = {
        "intent": "purchase",
        "payment_mode": "after_approval",
        "items": [{"name": "milk, 1 L", "qty": 2}],
        "goal": "Buy 2 L milk",
        "max_total_inr": 200,
    }
    out.update(changes)
    return out


def test_purchase_maps_field_by_field(monkeypatch):
    fake(monkeypatch, base())
    brief = planner.plan("Order milk", PROFILE, URL)
    assert brief.intent == "purchase" and brief.payment_mode == "after_approval"
    assert [(i.name, i.qty) for i in brief.items] == [("milk, 1 L", 2)]
    assert brief.store_url == URL and brief.user_phone == PROFILE["phone"]
    assert brief.goal == "Buy 2 L milk" and brief.max_total_inr == 200
    assert brief.task_id


def test_task_ids_are_fresh(monkeypatch):
    fake(monkeypatch, base())
    assert planner.plan("a", PROFILE, URL).task_id != planner.plan("a", PROFILE, URL).task_id


def test_lookup_never_pays_even_if_model_said_after_approval(monkeypatch):
    fake(monkeypatch, base(intent="lookup"))
    brief = planner.plan("price of milk?", PROFILE, URL)
    assert brief.intent == "lookup" and brief.payment_mode == "never" and not brief.may_pay


def test_unknown_intent_becomes_lookup(monkeypatch):
    fake(monkeypatch, base(intent="refund"))
    brief = planner.plan("x", PROFILE, URL)
    assert brief.intent == "lookup" and brief.payment_mode == "never"


def test_unknown_payment_mode_becomes_never(monkeypatch):
    fake(monkeypatch, base(payment_mode="always"))
    brief = planner.plan("x", PROFILE, URL)
    assert brief.payment_mode == "never" and not brief.may_pay


def test_purchase_without_items_becomes_lookup(monkeypatch):
    fake(monkeypatch, base(items=[]))
    brief = planner.plan("buy something", PROFILE, URL)
    assert brief.intent == "lookup" and brief.payment_mode == "never"


def test_purchase_with_only_nameless_items_becomes_lookup(monkeypatch):
    fake(monkeypatch, base(items=[{"name": "  ", "qty": 1}, {"qty": 2}]))
    brief = planner.plan("buy", PROFILE, URL)
    assert brief.items == [] and brief.intent == "lookup" and not brief.may_pay


@pytest.mark.parametrize("qty", [None, "3", 0, -2, 1.5, True])
def test_bad_qty_becomes_one(monkeypatch, qty):
    fake(monkeypatch, base(items=[{"name": "bread", "qty": qty}]))
    assert planner.plan("x", PROFILE, URL).items[0].qty == 1


def test_missing_qty_becomes_one(monkeypatch):
    fake(monkeypatch, base(items=[{"name": "bread"}]))
    assert planner.plan("x", PROFILE, URL).items[0].qty == 1


def test_items_without_name_are_dropped(monkeypatch):
    fake(monkeypatch, base(items=[{"name": "", "qty": 1}, {"qty": 1}, {"name": 5}, "eggs", {"name": "eggs", "qty": 3}]))
    items = planner.plan("x", PROFILE, URL).items
    assert [(i.name, i.qty) for i in items] == [("eggs", 3)]


@pytest.mark.parametrize("limit", [None, 0, -5, "100", 99.5, True, False])
def test_bad_limit_becomes_none(monkeypatch, limit):
    fake(monkeypatch, base(max_total_inr=limit))
    assert planner.plan("x", PROFILE, URL).max_total_inr is None


@pytest.mark.parametrize("goal", ["", "   ", None])
def test_empty_goal_becomes_message(monkeypatch, goal):
    fake(monkeypatch, base(goal=goal))
    assert planner.plan("Order milk please", PROFILE, URL).goal == "Order milk please"


def test_llm_error_propagates(monkeypatch):
    def boom(*args, **kwargs):
        raise llm.LLMError("down")

    monkeypatch.setattr(planner.llm, "structured", boom)
    with pytest.raises(llm.LLMError):
        planner.plan("x", PROFILE, URL)


def test_prompt_has_message_and_schema_is_brief_schema(monkeypatch):
    seen = {}
    fake(monkeypatch, base(), seen)
    planner.plan("Order 3 kg onions", PROFILE, URL)
    assert "Order 3 kg onions" in seen["prompt"]
    assert seen["schema"] is BRIEF_SCHEMA


def test_planner_source_has_no_eval_text_and_no_regex():
    source = (ROOT / "agent" / "planner.py").read_text()
    for scenario in json.loads((ROOT / "evals" / "scenarios.json").read_text()):
        assert scenario["message"] not in source
    assert "import re" not in source and "from re " not in source
