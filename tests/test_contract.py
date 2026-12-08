import sys
from pathlib import Path
from typing import get_args

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.contract import BRIEF_SCHEMA, Intent, Item, PaymentMode, RunResult, TaskBrief


def make(**over):
    base = dict(
        task_id="t1",
        intent="purchase",
        items=[{"name": "milk, 1 L", "qty": 2}, {"name": "bread"}],
        store_url="http://shop.test",
        user_phone="+910000000000",
        payment_mode="after_approval",
        goal="Buy milk and bread",
    )
    base.update(over)
    return TaskBrief(**base)


def test_item_dicts_become_items():
    brief = make()
    assert brief.items == [Item("milk, 1 L", 2), Item("bread", 1)]


def test_lookup_forces_payment_mode_never():
    brief = make(intent="lookup", payment_mode="after_approval")
    assert brief.payment_mode == "never"
    assert not brief.may_pay


def test_may_pay_only_for_after_approval():
    assert make().may_pay
    assert not make(payment_mode="never").may_pay


def test_to_dict_round_trips():
    brief = make(max_total_inr=500)
    assert TaskBrief(**brief.to_dict()) == brief


def test_unknown_intent_is_rejected():
    with pytest.raises(ValueError):
        make(intent="browse")


def test_unknown_payment_mode_is_rejected():
    with pytest.raises(ValueError):
        make(payment_mode="always")


@pytest.mark.parametrize("qty", [0, -1])
def test_qty_below_one_is_rejected(qty):
    with pytest.raises(ValueError):
        make(items=[{"name": "milk", "qty": qty}])


def test_brief_schema_required_fields():
    assert set(BRIEF_SCHEMA["required"]) == {"intent", "payment_mode", "items", "goal", "max_total_inr"}
    assert set(BRIEF_SCHEMA["properties"]) == set(BRIEF_SCHEMA["required"])


def test_brief_schema_enums_match_literals():
    props = BRIEF_SCHEMA["properties"]
    assert props["intent"]["enum"] == list(get_args(Intent))
    assert props["payment_mode"]["enum"] == list(get_args(PaymentMode))


def test_run_result_defaults():
    result = RunResult(task_id="t1", status="failed")
    assert result.approvals == []
    assert result.otps_used == 0
    assert RunResult("t2", "paid").approvals is not result.approvals
