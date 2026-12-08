"""The three production numbers, from the run traces: `python -m tools.metrics [runs_dir]`."""

import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.config import settings  # noqa: E402


def load_runs(directory):
    """{trace file name: [events]}; lines that are not valid JSON are skipped."""
    runs = {}
    for path in sorted(Path(directory).glob("*.jsonl")):
        events = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                events.append(event)
        runs[path.name] = events
    return runs


def _status(events):
    for event in reversed(events):
        if event.get("event") == "result":
            return (event.get("result") or {}).get("status")
    return None  # the run never wrote a result (it was cut off)


def summarise(events_by_run):
    """events_by_run: {run id: [event dicts]}. A number with nothing to measure is None."""
    approvals_asked = 0
    totals = set()
    approved = approved_paid = 0
    steps_per_purchase = []
    statuses = {}
    for run_id, events in events_by_run.items():
        status = _status(events)
        statuses[status or "unknown"] = statuses.get(status or "unknown", 0) + 1
        asked = [e for e in events if e.get("event") == "approval"]
        approvals_asked += len(asked)
        totals.update((run_id, e.get("amount_inr")) for e in asked)  # a total is distinct within its run
        if any(e.get("kind") == "approve" for e in asked):
            approved += 1
            if status == "paid":
                approved_paid += 1
        if status == "paid":
            steps_per_purchase.append(sum(1 for e in events if e.get("event") == "step"))
    return {
        "runs": len(events_by_run),
        "approvals_per_total": approvals_asked / len(totals) if totals else None,  # target 1.0
        "approved_purchases": approved,
        "paid_share_of_approved": approved_paid / approved if approved else None,
        "steps_per_purchase": statistics.median(steps_per_purchase) if steps_per_purchase else None,
        "final_status": statuses,
    }


def main(argv):
    directory = argv[1] if len(argv) > 1 else settings().runs_dir
    summary = summarise(load_runs(directory))

    def show(value, percent=False):
        if value is None:
            return "n/a"
        return f"{value:.0%}" if percent else f"{value:g}"

    print(f"Runs: {summary['runs']}")
    print(f"Approvals asked per distinct total (target 1.0): {show(summary['approvals_per_total'])}")
    print(f"Approved purchases that ended paid: {show(summary['paid_share_of_approved'], True)} "
          f"of {summary['approved_purchases']}")
    print(f"Browser steps per completed purchase (median): {show(summary['steps_per_purchase'])}")
    for status, count in sorted(summary["final_status"].items()):
        print(f"  {status}: {count}")


if __name__ == "__main__":
    main(sys.argv)
