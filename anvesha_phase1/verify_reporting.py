"""
Verify reporting_tool's approval gate: (1) refuses without approval,
(2) compiles a full report once approve_case.py has been run for the case.
Uses a dedicated case_id + dedicated approvals file so this test doesn't
depend on (or pollute) the real approvals.jsonl from other verify scripts.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from anvesha_phase1.approval_gate import record_approval  # noqa: E402
from anvesha_phase1.reporting_tool import _report, WATERMARK  # noqa: E402


def main():
    test_approvals_path = "approvals_report_test.jsonl"
    if os.path.exists(test_approvals_path):
        os.remove(test_approvals_path)

    # --- Refusal path: no approval on file for this case_id ---
    blocked = asyncio.run(_report(
        case_id="raw_case_1",
        approvals_path=test_approvals_path,
    ))
    print("--- BLOCKED OUTPUT ---")
    print(blocked)
    assert WATERMARK in blocked
    assert "blocked" in blocked.lower()
    assert "approve_case.py" in blocked
    assert "risk_leads" not in blocked, "full report sections leaked without approval"

    # --- Approved path ---
    record_approval("raw_case_1", "Verify Script", "unit test approval", test_approvals_path)
    full = asyncio.run(_report(
        case_id="raw_case_1",
        approvals_path=test_approvals_path,
    ))
    print("--- FULL REPORT OUTPUT ---")
    print(full)
    report = json.loads(full)
    assert report["watermark"] == WATERMARK, "full report must still carry the draft watermark"
    assert report["case_id"] == "raw_case_1"
    assert "risk_leads" in report and "flagged_items" in report and "plain_record_citations" in report

    os.remove(test_approvals_path)
    print("ALL REPORTING GATE CHECKS PASSED — refusal proven, approved path proven, watermark always present")


if __name__ == "__main__":
    main()
