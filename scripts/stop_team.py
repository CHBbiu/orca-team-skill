"""Codex Stop hook. Read only the gate tied to the current coordinator session."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys


def decision(event):
    if event.get("hook_event_name") != "Stop" or not event.get("session_id"):
        return {}
    owner = event["session_id"]
    root = Path(os.environ["LOCALAPPDATA"]) / "Orca-Team"
    marker = root / "active" / (hashlib.sha256(owner.encode()).hexdigest() + ".json")
    if not marker.exists():
        return {}
    try:
        run_id = json.loads(marker.read_text(encoding="utf-8"))["run"]
        if not re.fullmatch("[0-9a-f]{32}", run_id):
            raise ValueError("Invalid run identifier")
        run = root / "runs" / run_id
        gate = json.loads((run / "gate.json").read_text(encoding="utf-8"))
        if gate["owner"] == owner and gate["phase"] in ("completed", "paused"):
            return {}
    except (OSError, KeyError, TypeError, ValueError):
        return {"decision": "block", "reason": "The /team acceptance record is unreadable. "
                "Recover this run's state before claiming completion."}
    return {
        "decision": "block",
        "reason": f"/team run {run_id} is still open. Check team.py status for {run}. "
                  "Collect the workers' results, correct failed items, verify, approve and finish. "
                  "Only for an actual blocker or user stop, pause with a reason and report incomplete.",
    }


if __name__ == "__main__":
    print(json.dumps(decision(json.load(sys.stdin))))
