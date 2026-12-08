"""The three production numbers, from hand-written traces."""

import json

from tools.metrics import load_runs, main, summarise


def approval(amount, kind):
    return {"event": "approval", "amount_inr": amount, "kind": kind}


def step():
    return {"event": "step", "tool": "click"}


def result(status):
    return {"event": "result", "result": {"status": status}}


def test_zero_runs():
    assert summarise({}) == {
        "runs": 0, "approvals_per_total": None, "approved_purchases": 0,
        "paid_share_of_approved": None, "steps_per_purchase": None, "final_status": {},
    }


def test_the_three_numbers():
    runs = {
        "a": [step()] * 4 + [approval(93, "approve")] + [result("paid")],
        "b": [step()] * 8 + [approval(93, "question"), approval(93, "approve"), result("paid")],
        "c": [step()] * 2 + [approval(120, "approve"), result("failed")],
        "d": [approval(50, "decline"), result("declined")],
        "e": [step(), result("answered")],
        "f": [step()],  # cut off before any result
    }
    summary = summarise(runs)
    assert summary["runs"] == 6
    assert summary["approvals_per_total"] == 5 / 4  # 5 asks over four (run, total) pairs
    assert summary["approved_purchases"] == 3
    assert summary["paid_share_of_approved"] == 2 / 3
    assert summary["steps_per_purchase"] == 6  # median of 4 and 8
    assert summary["final_status"] == {"paid": 2, "failed": 1, "declined": 1, "answered": 1, "unknown": 1}


def test_two_runs_that_each_ask_once_for_the_same_total_read_1():
    runs = {"a": [approval(93, "approve"), result("paid")], "b": [approval(93, "approve"), result("paid")]}
    assert summarise(runs)["approvals_per_total"] == 1.0


def test_a_paid_run_counts_even_if_a_total_is_asked_once_each():
    summary = summarise({"a": [approval(10, "approve"), step(), result("paid")]})
    assert summary["approvals_per_total"] == 1.0 and summary["steps_per_purchase"] == 1


def test_no_approved_purchases_gives_no_share():
    summary = summarise({"a": [approval(10, "decline"), result("declined")]})
    assert summary["paid_share_of_approved"] is None and summary["steps_per_purchase"] is None


def test_load_runs_skips_bad_lines_and_the_cli_prints(tmp_path, capsys):
    (tmp_path / "x-t.jsonl").write_text("\n".join([json.dumps(approval(5, "approve")), "not json", json.dumps(result("paid"))]))
    assert [e["event"] for e in load_runs(tmp_path)["x-t.jsonl"]] == ["approval", "result"]
    main(["metrics", str(tmp_path)])
    out = capsys.readouterr().out
    assert "Runs: 1" in out and "Approvals asked per distinct total (target 1.0): 1\n" in out
    assert "100% of 1" in out and "paid: 1" in out


def test_the_cli_handles_an_empty_or_missing_directory(tmp_path, capsys):
    main(["metrics", str(tmp_path / "nothing")])
    out = capsys.readouterr().out
    assert "Runs: 0" in out and "n/a" in out
