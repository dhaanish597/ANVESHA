import json
import logging
import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from pydantic import Field

from nat.plugin_api import Builder
from nat.plugin_api import FunctionBaseConfig
from nat.plugin_api import FunctionInfo
from nat.plugin_api import LLMFrameworkEnum
from nat.plugin_api import register_function

from . import audit_log
from .correlation_tool import get_bridges
from .timeline_tool import get_case_structured_anomalies
from .triage_tool import get_structured_flags

logger = logging.getLogger(__name__)

# Named weights, not magic numbers — hash-match escalations dominate since
# they represent the highest-confidence, human-reviewable signal; bridges
# are a medium-confidence cross-source correlation; timeline anomalies are
# the weakest, most speculative signal (a long gap could mean many things).
#
# NOTE on "cross_source_bridge": this signal comes from correlation_tool's
# get_bridges(), which is a real, correct, but NON-EXHAUSTIVE view of
# cross-source bridges. It can only recover a bridge if a durable `USED`
# graph edge exists, which requires a sender AND an extracted identifier to
# co-occur in the same record. A Person who appears in multiple source
# files but never has an identifier extracted from their messages (e.g.
# "Rohan Verma" in this project's demo data) will NOT show up here, even
# though a fresh _correlate() write-path run would report them as a bridge.
# Treat this weight as scoped to identifier-co-occurring bridges recoverable
# from the graph, not as an exhaustive/complete bridge detector.
RISK_WEIGHTS = {
    "hash_match_escalation": 60,
    "cross_source_bridge": 25,
    "timeline_anomaly": 10,
}
MAX_CASE_SCORE = 100


def case_source_file(case_id: str) -> str:
    """
    Map a case_id to the source_file it corresponds to. The project's case
    store has no separate case_id field — source_file (e.g. "raw_case_1.json")
    is the only existing partition key, so case_id is its stem.
    """
    return f"{case_id}.json"


def _load_store(store_path: str) -> dict:
    if os.path.exists(store_path):
        with open(store_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"records": []}


async def _score_case(
    case_id: str,
    store_path: str,
    manifest_path: str,
    neo4j_uri: str,
    neo4j_user: str,
    neo4j_password: str,
    anomaly_gap_hours: float,
    output_path: str,
) -> str:
    """
    Compute a transparent, weighted risk score for a case, writing a ranked
    lead list with traceable reasons to output_path. See RISK_WEIGHTS for the
    named weighting; no score is emitted without a specific record id, graph
    edge, or anomaly flag backing it.

    Note: the "cross_source_bridge" lead type is sourced from
    correlation_tool.get_bridges(), which only recovers bridges backed by a
    durable `USED` graph edge (sender + extracted identifier co-occurring in
    the same record). It is a real but non-exhaustive signal — an entity
    that appears across multiple source files without ever having an
    identifier extracted from their messages will not surface as a bridge
    lead here, even though it may still be a genuine cross-source link.
    """
    store = _load_store(store_path)
    records_by_id = {r["id"]: r for r in store["records"]}
    source_file = case_source_file(case_id)
    case_record_ids = {rid for rid, r in records_by_id.items() if r.get("source_file") == source_file}
    if not case_record_ids:
        return f"No records found for case_id {case_id!r} (expected source_file {source_file!r})."

    flags = await get_structured_flags(store_path, manifest_path)

    from .guardrails_middleware import check_pending_gate
    pending_ids = [f["record_id"] for f in flags if f.get("human_gate_pending")]
    if pending_ids:
        check_pending_gate(
            f"risk scoring for case {case_id} encountered {len(pending_ids)} human_gate_pending record(s): "
            f"{pending_ids} — confirming these are excluded from any content-bearing scoring input."
        )

    try:
        bridges = await get_bridges(neo4j_uri, neo4j_user, neo4j_password)
    except Exception as e:
        return (
            f"Error: could not read correlation bridges from Neo4j at {neo4j_uri}: {e}. "
            "Is the docker-compose Neo4j service running (docker compose up -d neo4j)?"
        )
    anomalies = await get_case_structured_anomalies(store_path, anomaly_gap_hours, case_record_ids)

    leads = []

    for flag in flags:
        if flag["flag"] == "hash_match_escalation" and flag["record_id"] in case_record_ids:
            leads.append({
                "lead_type": "hash_match_escalation",
                "record_id": flag["record_id"],
                "contribution": RISK_WEIGHTS["hash_match_escalation"],
                "reason": (
                    f"Record {flag['record_id']} hash-matched a flagged manifest entry "
                    f"(vics_category={flag['vics_category']})."
                ),
            })

    for (kind, value), files in bridges.items():
        if source_file in files:
            other_files = [f for f in files if f != source_file]
            leads.append({
                "lead_type": "cross_source_bridge",
                "entity": value,
                "contribution": RISK_WEIGHTS["cross_source_bridge"],
                "reason": f"{kind} {value!r} also appears in: {', '.join(other_files)}.",
            })

    # anomalies is already computed only from this case's own chronological
    # sequence (see get_case_structured_anomalies), so it can never span a
    # case boundary — no additional record_id/previous_record_id filter needed.
    for anomaly in anomalies:
        leads.append({
            "lead_type": "timeline_anomaly",
            "record_id": anomaly["record_id"],
            "contribution": RISK_WEIGHTS["timeline_anomaly"],
            "reason": (
                f"{anomaly['gap_hours']}h gap between record {anomaly['previous_record_id']} "
                f"and {anomaly['record_id']} exceeds the {anomaly_gap_hours}h anomaly threshold."
            ),
        })

    leads.sort(key=lambda lead: lead["contribution"], reverse=True)
    case_risk_score = min(MAX_CASE_SCORE, sum(lead["contribution"] for lead in leads))

    result = {
        "case_id": case_id,
        "case_risk_score": case_risk_score,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "weights": RISK_WEIGHTS,
        "leads": leads,
    }

    existing = {}
    if os.path.exists(output_path):
        with open(output_path, "r", encoding="utf-8") as f:
            existing = json.load(f)
    existing[case_id] = result
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(existing, f, indent=2)

    audit_log.log_event("RISK_SCORED", {"case_id": case_id, "case_risk_score": case_risk_score, "lead_count": len(leads)})

    lines = [f"Case {case_id!r}: risk score {case_risk_score}/{MAX_CASE_SCORE} from {len(leads)} lead(s)."]
    for lead in leads:
        subject = lead.get("record_id") or lead.get("entity")
        lines.append(f"  [+{lead['contribution']}] {lead['lead_type']} ({subject}): {lead['reason']}")
    return "\n".join(lines)


class RiskScoringToolConfig(FunctionBaseConfig, name="risk_scoring_tool"):
    """Configuration for the transparent, weighted case risk scorer."""
    store_path: str = Field(default="case_store.json", description="Path to the shared JSON case store.")
    manifest_path: str = Field(default="data/fake_media_manifest.json", description="Path to the dummy hash manifest.")
    neo4j_uri: str = Field(default="bolt://localhost:7687", description="Bolt URI of the Neo4j instance.")
    neo4j_user: str = Field(default="neo4j", description="Neo4j username.")
    anomaly_gap_hours: float = Field(default=48.0, description="Timeline anomaly gap threshold, in hours.")
    output_path: str = Field(default="risk_scores.json", description="Path to write ranked risk-scoring output.")


@register_function(config_type=RiskScoringToolConfig, framework_wrappers=[LLMFrameworkEnum.LANGCHAIN])
async def risk_scoring_tool_function(config: RiskScoringToolConfig, builder: Builder):

    async def _risk_scoring_tool(case_id: str) -> str:
        """
        Compute a transparent, weighted risk score (0-100) for a case using
        current triage flags, correlation graph bridges, and timeline
        anomalies — never an LLM black box.

        What it does: pulls hash-match escalations, cross-source-file entity
        bridges, and timeline anomalies for the given case, applies named
        weights (hash-match escalations weighted highest, cross-source
        bridges medium, timeline anomalies lowest), and writes a ranked list
        of specific leads — each with its contribution and a traceable
        reason citing the exact record id, graph entity, or anomaly gap
        behind it — into risk_scores.json.

        Argument: `case_id` is the case's source-file stem (e.g.
        "raw_case_1" for data ingested from raw_case_1.json).

        Return value: a summary line with the case's overall risk score,
        followed by one line per contributing lead with its weight and
        reason. Requires triage_tool and correlation_tool to have already
        been run at least once against this case store.

        Use this tool after triage, correlation, and timeline have all run,
        to get a ranked, explainable priority order for analyst attention.
        """
        # nat's CLI does not reliably load .env in every invocation context
        # (discovered in Task 16); load it defensively here so NEO4J_PASSWORD
        # doesn't silently resolve to an empty string under nat run/mcp serve.
        load_dotenv()
        neo4j_password = os.environ.get("NEO4J_PASSWORD", "")
        return await _score_case(
            case_id, config.store_path, config.manifest_path, config.neo4j_uri,
            config.neo4j_user, neo4j_password, config.anomaly_gap_hours, config.output_path,
        )

    yield FunctionInfo.from_fn(
        _risk_scoring_tool,
        description=(
            "Computes a transparent, weighted 0-100 risk score for a case from triage flags, correlation "
            "bridges, and timeline anomalies, writing a ranked lead list with traceable reasons to risk_scores.json."
        ),
    )
