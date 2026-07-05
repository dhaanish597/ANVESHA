"""Verify risk_scoring_tool._score_case (no NAT runtime). Assumes ingestion,
correlation, and triage have already been run against case_store.json / Neo4j
in this environment (same precondition as verify_correlation.py)."""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from anvesha_phase1.risk_scoring_tool import _score_case  # noqa: E402
from dotenv import load_dotenv  # noqa: E402


def main():
    load_dotenv()
    neo4j_password = os.environ.get("NEO4J_PASSWORD", "")
    result_text = asyncio.run(_score_case(
        case_id="raw_case_1",
        store_path="case_store.json",
        manifest_path="data/fake_media_manifest.json",
        neo4j_uri="bolt://localhost:7687",
        neo4j_user="neo4j",
        neo4j_password=neo4j_password,
        anomaly_gap_hours=48.0,
        output_path="risk_scores.json",
    ))
    print(result_text)

    assert os.path.exists("risk_scores.json"), "risk_scores.json was not written"
    with open("risk_scores.json", "r", encoding="utf-8") as f:
        data = json.load(f)
    assert "raw_case_1" in data
    entry = data["raw_case_1"]
    assert 0 <= entry["case_risk_score"] <= 100
    assert all("reason" in lead for lead in entry["leads"]), "every lead must carry a reason"

    print("ALL RISK SCORING CHECKS PASSED")


if __name__ == "__main__":
    main()
