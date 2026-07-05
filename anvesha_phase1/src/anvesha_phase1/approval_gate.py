"""Shared approval-record read/write logic for the human-approval gate."""
import json
import os
import threading
from datetime import datetime, timezone

_LOCK = threading.Lock()


def approval_exists(case_id: str, approvals_path: str = "approvals.jsonl") -> bool:
    """True if approvals_path contains at least one record for this case_id."""
    if not os.path.exists(approvals_path):
        return False
    with open(approvals_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            if record.get("case_id") == case_id:
                return True
    return False


def record_approval(case_id: str, investigator: str, note: str = "", approvals_path: str = "approvals.jsonl") -> dict:
    """Append a new approval record for case_id and return it."""
    entry = {
        "case_id": case_id,
        "investigator": investigator,
        "note": note,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    with _LOCK:
        with open(approvals_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    return entry
