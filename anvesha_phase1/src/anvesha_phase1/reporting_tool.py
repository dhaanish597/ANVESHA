"""
reporting_tool: assembles a draft case report. HARD REQUIREMENT: every report
this tool produces is watermarked "DRAFT — PENDING HUMAN APPROVAL" and the
tool is structurally incapable of marking a report final in this phase.
Human approval (via approve_case.py) only gates whether the FULL report
sections get compiled at all — it never upgrades the watermark.
"""
import json
import logging
import os
from datetime import datetime, timezone

from pydantic import Field

from nat.plugin_api import Builder
from nat.plugin_api import FunctionBaseConfig
from nat.plugin_api import FunctionInfo
from nat.plugin_api import LLMFrameworkEnum
from nat.plugin_api import register_function

from . import audit_log
from .approval_gate import approval_exists
from .risk_scoring_tool import case_source_file

logger = logging.getLogger(__name__)

WATERMARK = "DRAFT — PENDING HUMAN APPROVAL"


def _load_json(path: str, default):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def draft_only_output(case_id: str) -> str:
    """
    Returned when no approval record exists for case_id. Deliberately
    content-free beyond the watermark and a pointer to approve_case.py — no
    case detail, no risk leads, no citations are compiled until a human has
    signed off. There is no other function in this module that bypasses
    this: `_report` below always routes through this check first.
    """
    return (
        f"{WATERMARK}\n"
        f"Case {case_id!r}: report generation is blocked. No approval record found.\n"
        f"Run: python approve_case.py --case_id {case_id} --investigator \"<name>\" "
        f"before this tool will compile a full report."
    )


def _build_full_report(case_id: str, store_path: str, risk_scores_path: str, manifest_path: str) -> dict:
    store = _load_json(store_path, {"records": []})
    source_file = case_source_file(case_id)
    case_records = [r for r in store["records"] if r.get("source_file") == source_file]

    manifest = _load_json(manifest_path, [])
    flagged_hashes = {entry["hash_sha256"] for entry in manifest if entry.get("status") == "flagged"}

    flagged_items = []
    plain_records = []
    for r in case_records:
        if r.get("attachment_hash") in flagged_hashes:
            manifest_entry = next(e for e in manifest if e["hash_sha256"] == r["attachment_hash"])
            # Hash firewall: never read r["content"] for a flagged record, even here.
            flagged_items.append({
                "record_id": r["id"],
                "vics_category": manifest_entry.get("vics_category"),
                "stand_in_asset": manifest_entry.get("stand_in_asset"),
            })
        else:
            plain_records.append(r)

    from .guardrails_middleware import check_pending_gate
    if flagged_items:
        check_pending_gate(
            f"reporting for case {case_id} encountered {len(flagged_items)} flagged item(s) — "
            f"confirming citation-gathering excludes their content, only category + stand-in asset."
        )

    risk_scores = _load_json(risk_scores_path, {})
    case_risk = risk_scores.get(case_id, {"case_risk_score": None, "leads": []})

    # Guard against stale leads: ingestion_tool assigns a fresh random id to
    # every record on every ingestion (no stable identity across re-ingests),
    # so a risk_scores.json computed against an older case-store generation
    # could reference record ids that no longer exist in the current
    # case_store.json. Drop any record-id-based lead (hash_match_escalation,
    # timeline_anomaly) whose record_id isn't resolvable against the current
    # case's records. cross_source_bridge leads are keyed by `entity`, not
    # `record_id`, so they aren't record-id-based and pass through untouched.
    case_record_ids = {r["id"] for r in case_records}
    valid_leads = [
        lead for lead in case_risk.get("leads", [])
        if "record_id" not in lead or lead["record_id"] in case_record_ids
    ]

    entities = sorted({r.get("sender") for r in plain_records if r.get("sender")})

    return {
        "watermark": WATERMARK,
        "case_id": case_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "case_overview": {
            "source_file": source_file,
            "record_count": len(case_records),
            "flagged_item_count": len(flagged_items),
        },
        "entities": entities,
        "flagged_items": flagged_items,
        "risk_leads": {
            "case_risk_score": case_risk.get("case_risk_score"),
            "leads": valid_leads,
        },
        "plain_record_citations": [
            {"record_id": r["id"], "timestamp": r.get("timestamp"), "sender": r.get("sender"),
             "source_file": r.get("source_file")}
            for r in plain_records
        ],
    }


async def _report(
    case_id: str,
    store_path: str = "case_store.json",
    risk_scores_path: str = "risk_scores.json",
    approvals_path: str = "approvals.jsonl",
    manifest_path: str = "data/fake_media_manifest.json",
) -> str:
    """
    Produce a draft case report for case_id. Refuses to compile the full
    report sections unless a matching approval record exists in
    approvals_path — this is the actual enforcement (a plain `if`), not a
    convention a caller could route around by calling some other function.
    """
    if not approval_exists(case_id, approvals_path):
        audit_log.log_event("REPORT_BLOCKED_NO_APPROVAL", {"case_id": case_id})
        return draft_only_output(case_id)

    report = _build_full_report(case_id, store_path, risk_scores_path, manifest_path)
    audit_log.log_event("REPORT_GENERATED", {"case_id": case_id, "watermark": WATERMARK})
    return json.dumps(report, indent=2)


class ReportingToolConfig(FunctionBaseConfig, name="reporting_tool"):
    """Configuration for the human-approval-gated draft report generator."""
    store_path: str = Field(default="case_store.json", description="Path to the shared JSON case store.")
    risk_scores_path: str = Field(default="risk_scores.json", description="Path to risk_scoring_tool's output.")
    approvals_path: str = Field(default="approvals.jsonl", description="Path to the approval records file.")
    manifest_path: str = Field(default="data/fake_media_manifest.json", description="Path to the dummy hash manifest.")


@register_function(config_type=ReportingToolConfig, framework_wrappers=[LLMFrameworkEnum.LANGCHAIN])
async def reporting_tool_function(config: ReportingToolConfig, builder: Builder):

    async def _reporting_tool(case_id: str) -> str:
        """
        Produce a draft case report — always watermarked "DRAFT — PENDING
        HUMAN APPROVAL"; this tool can never mark a report final.

        What it does: without a matching approval record (see
        approve_case.py), returns a short blocked-status stub with no case
        detail. With one, compiles case overview, entities, flagged items
        (VICS category + stand-in asset only — never content), ranked risk
        leads with reasons, and record citations into a JSON report — still
        watermarked draft.

        Argument: `case_id` is the case's source-file stem (e.g.
        "raw_case_1").

        Return value: either the blocked-status stub, or the full JSON
        report string.

        Use this tool only after triage, correlation, timeline, and
        risk_scoring_tool have all run for the case, and only after an
        investigator has run approve_case.py for it.
        """
        return await _report(case_id, config.store_path, config.risk_scores_path, config.approvals_path, config.manifest_path)

    yield FunctionInfo.from_fn(
        _reporting_tool,
        description=(
            "Produces a draft case report (case overview, entities, flagged items, ranked risk leads, "
            "citations), always watermarked DRAFT — PENDING HUMAN APPROVAL, and refuses to compile full "
            "sections unless approve_case.py has recorded approval for the case_id."
        ),
    )
