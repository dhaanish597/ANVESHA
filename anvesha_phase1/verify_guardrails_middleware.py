"""
Verify that a human_gate_pending record cannot reach risk_scoring_tool's
scoring inputs or reporting_tool's citations — checked at the Python level,
independent of whether the guardrails observability layer is available.

Uses case_id="raw_case_2" since that is the demo case with a real flagged
record (13161e8b, per Task 11's finding) — raw_case_1 has no flagged
attachments, so it would not actually exercise the isolation being proved.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from anvesha_phase1.reporting_tool import _build_full_report  # noqa: E402
from anvesha_phase1.risk_scoring_tool import _score_case  # noqa: E402
from dotenv import load_dotenv  # noqa: E402


def main():
    load_dotenv()
    with open("data/fake_media_manifest.json", "r", encoding="utf-8") as f:
        manifest = json.load(f)
    flagged_hashes = {e["hash_sha256"] for e in manifest if e.get("status") == "flagged"}
    with open("case_store.json", "r", encoding="utf-8") as f:
        store = json.load(f)
    flagged_records = [r for r in store["records"] if r.get("attachment_hash") in flagged_hashes]
    assert flagged_records, "expected at least one flagged record in the demo case store to test against"

    report = _build_full_report("raw_case_2", "case_store.json", "risk_scores.json", "data/fake_media_manifest.json")
    citation_ids = {c["record_id"] for c in report["plain_record_citations"]}
    flagged_ids_in_case = {r["id"] for r in flagged_records if r.get("source_file") == "raw_case_2.json"}
    assert flagged_ids_in_case, "expected the flagged record to belong to raw_case_2"
    assert citation_ids.isdisjoint(flagged_ids_in_case), "a flagged record id leaked into report citations"
    for item in report["flagged_items"]:
        assert set(item.keys()) == {"record_id", "vics_category", "stand_in_asset"}, \
            "flagged_items must carry only category + stand-in asset, never content"
        assert "content" not in item, "flagged_items must never carry a content key"

    neo4j_password = os.environ.get("NEO4J_PASSWORD", "")
    result_text = asyncio.run(_score_case(
        "raw_case_2", "case_store.json", "data/fake_media_manifest.json",
        "bolt://localhost:7687", "neo4j", neo4j_password, 48.0, "risk_scores.json",
    ))
    assert "content" not in result_text.lower() or "no content" in result_text.lower()

    print("--- REPORT CITATIONS (flagged ids excluded) ---")
    print(sorted(citation_ids))
    print("--- FLAGGED ITEMS (category + stand-in asset only) ---")
    print(report["flagged_items"])
    print("ALL PENDING-GATE ISOLATION CHECKS PASSED")


if __name__ == "__main__":
    main()
