import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.gate import GateClosed, PaymentGate


def test_pay_refused_before_approval():
    with pytest.raises(GateClosed):
        PaymentGate("after_approval").check_pay(93)


def test_approval_opens_the_gate_for_that_exact_total_only():
    gate = PaymentGate("after_approval")
    gate.approve(93)
    gate.check_pay(93)
    with pytest.raises(GateClosed):
        gate.check_pay(94)


def test_string_total_is_treated_as_int():
    gate = PaymentGate("after_approval")
    gate.approve("93")
    gate.check_pay(93)
    gate.check_pay("93")
    assert gate.approved_total == 93


def test_refuse_closes_the_gate():
    gate = PaymentGate("after_approval")
    gate.approve(93)
    gate.refuse(93, "decline")
    with pytest.raises(GateClosed):
        gate.check_pay(93)
    assert gate.approved_total is None


def test_refusing_another_total_keeps_the_approval():
    gate = PaymentGate("after_approval")
    gate.approve(93)
    gate.refuse(120, "decline")
    gate.check_pay(93)


def test_new_approval_replaces_the_old_total():
    gate = PaymentGate("after_approval")
    gate.approve(93)
    gate.approve(120)
    gate.check_pay(120)
    with pytest.raises(GateClosed):
        gate.check_pay(93)


def test_already_answered_returns_the_final_kind():
    gate = PaymentGate("after_approval")
    assert gate.already_answered(93) is None
    gate.approve(93)
    assert gate.already_answered(93) == "approve"
    gate.refuse(93, "decline")
    assert gate.already_answered("93") == "decline"
    assert gate.already_answered(120) is None


def test_mode_never_refuses_approve_and_pay():
    gate = PaymentGate("never")
    assert not gate.may_pay
    with pytest.raises(GateClosed):
        gate.approve(93)
    with pytest.raises(GateClosed):
        gate.check_pay(93)
