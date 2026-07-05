import json
import logging
import os

from pydantic import Field

from nat.plugin_api import Builder
from nat.plugin_api import FunctionBaseConfig
from nat.plugin_api import FunctionInfo
from nat.plugin_api import LLMFrameworkEnum
from nat.plugin_api import LLMRef
from nat.plugin_api import register_function

from . import audit_log

logger = logging.getLogger(__name__)

# Keyword rules for the rule-based fallback classifier. Order matters only in
# that ties are broken by whichever category is checked first in a dict, so
# keep this deliberately simple and non-overlapping where possible.
_CATEGORY_KEYWORDS = {
    "financial": [
        "invoice", "wire transfer", "payment", "bank", "refund", "transaction", "quote", "amount", "finance",
    ],
    "logistics": [
        "consignment", "shipment", "shipper", "manifest", "customs", "pallet", "freight", "delivery", "warehouse",
    ],
    "personal": ["cafe", "meet", "call me", "family", "phone", "backup contact"],
}
DEFAULT_CATEGORY = "general"


class TriageToolConfig(FunctionBaseConfig, name="triage_tool"):
    """
    Configuration for the triage tool, which categorises case store records and
    escalates any attachment whose hash matches a flagged entry in the media manifest.
    """
    store_path: str = Field(default="case_store.json", description="Path to the shared JSON case store.")
    manifest_path: str = Field(default="data/fake_media_manifest.json",
                                description="Path to the dummy hash manifest used for simulated hash matching.")
    llm_name: LLMRef | None = Field(
        default=None,
        description=("Optional LLM used for free-text classification instead of the rule-based keyword "
                      "classifier. If unset, classification is purely rule-based."),
    )


def _load_store(store_path: str) -> dict:
    if os.path.exists(store_path):
        with open(store_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"records": []}


def _load_manifest(manifest_path: str) -> dict:
    """Load the dummy hash manifest into a hash -> entry lookup dict."""
    if not os.path.exists(manifest_path):
        return {}
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    return {entry["hash_sha256"]: entry for entry in manifest}


def _classify_rule_based(content: str) -> str:
    text = (content or "").lower()
    scores = {category: sum(1 for kw in kws if kw in text) for category, kws in _CATEGORY_KEYWORDS.items()}
    best_category, best_score = max(scores.items(), key=lambda kv: kv[1])
    return best_category if best_score > 0 else DEFAULT_CATEGORY


async def _classify(content: str, llm) -> str:
    """Classify message content, preferring the LLM when one is wired in and falling back to rules on any failure."""
    if llm is not None:
        try:
            prompt = (
                "Classify the following investigative chat message into exactly one category: "
                "financial, logistics, personal, or general. Respond with only the single category word.\n\n"
                f"Message: {content}"
            )
            response = await llm.ainvoke(prompt)
            text = response.content if hasattr(response, "content") else str(response)
            category = (text or "").strip().lower().split()[0] if text else ""
            if category in _CATEGORY_KEYWORDS or category == DEFAULT_CATEGORY:
                return category
        except Exception:
            logger.exception("LLM classification failed, falling back to rule-based classifier")
    return _classify_rule_based(content)


async def _build_flag_records(records: list[dict], hash_lookup: dict, llm=None) -> list[dict]:
    """
    Structured pass over records producing flag entries. Hash firewall
    applies identically to the text-output path: a flagged record's
    `content` is never read, only manifest fields.
    """
    flag_records = []
    for record in records:
        record_id = record["id"]
        attachment_hash = record.get("attachment_hash")
        manifest_entry = hash_lookup.get(attachment_hash) if attachment_hash else None

        if manifest_entry and manifest_entry.get("status") == "flagged":
            vics_category = manifest_entry.get("vics_category")
            audit_log.log_event("HASH_MATCH_ESCALATION", {
                "record_id": record_id,
                "vics_category": vics_category,
            })
            flag_records.append({
                "record_id": record_id,
                "flag": "hash_match_escalation",
                "vics_category": vics_category,
                "stand_in_asset": manifest_entry.get("stand_in_asset"),
                "human_gate_pending": True,
            })
            continue

        category = await _classify(record.get("content"), llm)
        audit_log.log_event("CONTENT_CATEGORIZED", {
            "record_id": record_id,
            "vics_category": category,
        })
        flag_records.append({
            "record_id": record_id,
            "flag": "categorized",
            "vics_category": category,
            "stand_in_asset": None,
            "human_gate_pending": False,
        })
    return flag_records


async def _triage(store_path: str, manifest_path: str, llm=None, record_id: str = "") -> str:
    """
    Categorise every record in the case store, escalating any record whose
    attachment_hash matches a flagged entry in the media manifest.

    Hash firewall: a record that hits a flagged hash never has its `content`
    read for classification or passed anywhere beyond this function. Only the
    manifest's own `vics_category` / `stand_in_asset` fields (never real
    content) are surfaced, and the record is marked human_gate_pending so any
    future media-analysis tool must be explicitly pointed at it rather than
    receiving it by default.

    If `record_id` is non-empty, only that record is triaged.
    """
    store = _load_store(store_path)
    hash_lookup = _load_manifest(manifest_path)

    records = store["records"]
    if record_id:
        records = [r for r in records if r["id"] == record_id]
        if not records:
            return f"No record found with id {record_id!r}."
    if not records:
        return "No records in the case store yet. Run ingestion_tool first."

    flag_records = await _build_flag_records(records, hash_lookup, llm)

    escalated = sum(1 for f in flag_records if f["flag"] == "hash_match_escalation")
    categorized = len(flag_records) - escalated

    lines = [f"Triaged {len(records)} record(s): {escalated} escalated (human gate pending), {categorized} categorized."]
    for f in flag_records:
        if f["flag"] == "hash_match_escalation":
            lines.append(
                f"[{f['record_id']}] ESCALATED — vics_category={f['vics_category']}, "
                f"stand_in_asset={f['stand_in_asset']}, human_gate_pending=True"
            )
        else:
            lines.append(f"[{f['record_id']}] category={f['vics_category']}, human_gate_pending=False")
    return "\n".join(lines)


async def get_structured_flags(store_path: str, manifest_path: str, llm=None) -> list[dict]:
    """
    Structured equivalent of _triage's per-record output, for tools (e.g.
    risk_scoring_tool) that need programmatic access instead of text. Applies
    the same hash firewall: flagged records never have `content` read.
    """
    store = _load_store(store_path)
    hash_lookup = _load_manifest(manifest_path)
    records = store["records"]
    if not records:
        return []
    return await _build_flag_records(records, hash_lookup, llm)


@register_function(config_type=TriageToolConfig, framework_wrappers=[LLMFrameworkEnum.LANGCHAIN])
async def triage_tool_function(config: TriageToolConfig, builder: Builder):

    llm = None
    if config.llm_name is not None:
        llm = await builder.get_llm(config.llm_name, wrapper_type=LLMFrameworkEnum.LANGCHAIN)

    async def _triage_tool(record_id: str = "") -> str:
        """
        Categorise every record currently in the shared case store, and escalate
        any record whose attachment_hash matches a flagged entry in the dummy
        media manifest.

        What it does: for each record with no attachment_hash, assigns a simple
        category (financial, logistics, personal, or general). For a record with
        an attachment_hash found in the manifest as "clean", categorises it
        normally. For a record with an attachment_hash found in the manifest as
        "flagged", it does NOT categorise or read the message content at all —
        instead it emits a text-only VICS-style flag (category and a stand-in
        asset filename only, never real content), logs a HASH_MATCH_ESCALATION
        audit event, and marks the record human_gate_pending so a human must
        acknowledge it before any further automated processing.

        Argument: `record_id` is optional. Leave it blank to triage every record
        in the case store, or pass a specific record id to triage just that one.

        Return value: a summary line with counts, followed by one line per
        record showing its id and either its category or its escalation status.

        Use this tool to sweep the case store for anything that needs analyst
        attention before deeper investigation (correlation, timeline) continues.
        """
        return await _triage(config.store_path, config.manifest_path, llm, record_id)

    yield FunctionInfo.from_fn(
        _triage_tool,
        description=(
            "Categorises every record in the shared case store (financial, logistics, personal, general) "
            "and escalates any record whose attachment hash matches a flagged entry in the media manifest, "
            "marking it human_gate_pending without ever reading its content."
        ),
    )
