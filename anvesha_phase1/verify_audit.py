import json
from collections import Counter

counts = Counter()
try:
    with open("audit_log.jsonl", "r") as f:
        for line in f:
            if not line.strip(): continue
            event = json.loads(line).get("event")
            counts[event] += 1

    print("Audit Log Event Counts:")
    for k, v in counts.items():
        print(f"  {k}: {v}")
except FileNotFoundError:
    print("audit_log.jsonl not found.")
