"""
Standalone CLI for an investigator to record human approval of a case before
reporting_tool will produce anything beyond a draft stub. Run manually:

    python approve_case.py --case_id raw_case_1 --investigator "J. Rao" --note "reviewed leads, cleared for report"
"""
import argparse
import sys
sys.path.insert(0, "src")

from anvesha_phase1 import audit_log
from anvesha_phase1.approval_gate import record_approval


def main():
    parser = argparse.ArgumentParser(description="Record human approval for a case.")
    parser.add_argument("--case_id", required=True)
    parser.add_argument("--investigator", required=True)
    parser.add_argument("--note", default="")
    args = parser.parse_args()

    entry = record_approval(args.case_id, args.investigator, args.note)
    audit_log.log_event("HUMAN_APPROVAL_RECORDED", {
        "case_id": entry["case_id"],
        "investigator": entry["investigator"],
    })
    print(f"Approval recorded: case_id={entry['case_id']!r} investigator={entry['investigator']!r} at {entry['timestamp']}")


if __name__ == "__main__":
    main()
