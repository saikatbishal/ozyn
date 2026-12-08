import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent import replies
from agent.replies import KINDS, Reading, SCHEMA


def fake_structured(monkeypatch, filled, seen=None):
    def structured(system, prompt, name, description, schema, model=None):
        if seen is not None:
            seen.update(prompt=prompt, schema=schema)
        return filled

    monkeypatch.setattr(replies.llm, "structured", structured)


@pytest.mark.parametrize("kind", KINDS)
def test_each_kind_maps_to_a_reading(monkeypatch, kind):
    fake_structured(monkeypatch, {"kind": kind, "max_total_inr": None, "question": "q?", "change": "c"})
    assert replies.classify("hi", 93, "Milk") == Reading(kind, None, "q?", "c")


def test_an_unknown_kind_becomes_unclear(monkeypatch):
    fake_structured(monkeypatch, {"kind": "maybe", "max_total_inr": None})
    assert replies.classify("hi", 93, "Milk").kind == "unclear"
    fake_structured(monkeypatch, {})
    assert replies.classify("hi", 93, "Milk").kind == "unclear"


def test_a_whole_rupee_limit_is_kept(monkeypatch):
    fake_structured(monkeypatch, {"kind": "conditional", "max_total_inr": 100})
    assert replies.classify("up to 100", 93, "Milk").max_total_inr == 100
    fake_structured(monkeypatch, {"kind": "conditional", "max_total_inr": 0})
    assert replies.classify("free only", 93, "Milk").max_total_inr == 0


@pytest.mark.parametrize("bad", ["100", 99.5, -1, True, False, [100], None])
def test_a_limit_that_is_not_a_non_negative_int_becomes_none(monkeypatch, bad):
    fake_structured(monkeypatch, {"kind": "conditional", "max_total_inr": bad})
    assert replies.classify("under 100", 93, "Milk").max_total_inr is None


def test_the_prompt_carries_the_reply_the_amount_and_the_summary(monkeypatch):
    seen = {}
    fake_structured(monkeypatch, {"kind": "approve"}, seen)
    replies.classify("sure thing", 93, "2 x Milk, delivery 25")
    assert "sure thing" in seen["prompt"]
    assert "93" in seen["prompt"]
    assert "2 x Milk, delivery 25" in seen["prompt"]


def test_the_limit_is_described_as_inclusive_whole_rupees():
    description = SCHEMA["properties"]["max_total_inr"]["description"]
    assert "inclusive" in description and "whole rupees" in description
    assert "'below 500' -> 499" in description and "'500 or less' -> 500" in description
    assert "'up to 300' -> 300" in description


def test_answer_question_sends_page_total_and_question(monkeypatch):
    seen = {}

    def text(system, prompt, model=None, max_tokens=300):
        seen["prompt"] = prompt
        return "Delivery is ₹25."

    monkeypatch.setattr(replies.llm, "text", text)
    assert replies.answer_question("is delivery included?", "Delivery fee 25", 93) == "Delivery is ₹25."
    for part in ("Delivery fee 25", "93", "is delivery included?"):
        assert part in seen["prompt"]


def test_an_empty_answer_becomes_a_fixed_sentence_with_the_total(monkeypatch):
    monkeypatch.setattr(replies.llm, "text", lambda *a, **k: "")
    answer = replies.answer_question("why?", "page", 93)
    assert answer and "₹93" in answer
