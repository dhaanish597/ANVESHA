"""Append-only audit trail for ANVESHA tool invocations."""

import json
import threading
from datetime import datetime
from datetime import timezone

_LOCK = threading.Lock()
_AUDIT_LOG_PATH = "audit_log.jsonl"


def log_event(event_type: str, details: dict) -> None:
    """
    Append a single newline-delimited JSON entry to the audit log.

    Args:
        event_type (str): A short label for the kind of event (e.g. "ingestion", "retrieval").
        details (dict): Arbitrary JSON-serializable fields to attach to the entry.

    Returns:
        None
    """
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": event_type,
        **details,
    }
    with _LOCK:
        with open(_AUDIT_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
