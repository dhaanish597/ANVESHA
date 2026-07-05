"""Verify approval_gate.py + approve_case.py's audit logging (no NAT runtime)."""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
from anvesha_phase1.approval_gate import approval_exists  # noqa: E402


def main():
    test_approvals_path = "approvals_test.jsonl"
    if os.path.exists(test_approvals_path):
        os.remove(test_approvals_path)

    from anvesha_phase1.approval_gate import record_approval
    assert approval_exists("case_never_approved", test_approvals_path) is False

    record_approval("case_x", "Test Investigator", "unit test note", test_approvals_path)
    assert approval_exists("case_x", test_approvals_path) is True
    assert approval_exists("case_y", test_approvals_path) is False

    os.remove(test_approvals_path)

    audit_before = 0
    if os.path.exists("audit_log.jsonl"):
        with open("audit_log.jsonl", "r", encoding="utf-8") as f:
            audit_before = sum(1 for _ in f)

    subprocess.run(
        [sys.executable, "approve_case.py", "--case_id", "raw_case_1", "--investigator", "Verify Script", "--note", "cli smoke test"],
        check=True,
    )

    with open("audit_log.jsonl", "r", encoding="utf-8") as f:
        lines = f.readlines()
    assert len(lines) == audit_before + 1
    last_event = json.loads(lines[-1])
    assert last_event["event"] == "HUMAN_APPROVAL_RECORDED"
    assert last_event["case_id"] == "raw_case_1"

    assert approval_exists("raw_case_1", "approvals.jsonl") is True

    print("ALL APPROVAL GATE CHECKS PASSED")


if __name__ == "__main__":
    main()
