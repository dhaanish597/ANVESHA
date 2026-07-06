import json
import logging
import os
from datetime import datetime

from pydantic import Field

from nat.plugin_api import Builder
from nat.plugin_api import FunctionBaseConfig
from nat.plugin_api import FunctionInfo
from nat.plugin_api import LLMFrameworkEnum
from nat.plugin_api import register_function

from . import audit_log

logger = logging.getLogger(__name__)


class TimelineToolConfig(FunctionBaseConfig, name="timeline_tool"):
    """
    Configuration for the timeline tool, which orders case store records
    chronologically and flags anomalous gaps between consecutive events.
    """
    store_path: str = Field(default="case_store.json", description="Path to the shared JSON case store.")
    anomaly_gap_hours: float = Field(
        default=48.0,
        description="Gap between consecutive events, in hours, that triggers an anomaly flag.",
    )


def _load_store(store_path: str) -> dict:
    if os.path.exists(store_path):
        with open(store_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"records": []}


def _parse_timestamp(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


async def _timeline(store_path: str, anomaly_gap_hours: float, date_filter: str = "") -> str:
    """
    Sort every record in the case store by timestamp, group by calendar date,
    and flag any gap between consecutive events exceeding anomaly_gap_hours.

    Anomalies are always computed against the full, unfiltered sequence. If
    `date_filter` (YYYY-MM-DD) is non-empty, only that date's lines are
    included in the returned timeline.
    """
    store = _load_store(store_path)
    records = store["records"]
    if not records:
        return "No records in the case store yet. Run ingestion_tool first."

    parsed = []
    for record in records:
        ts = record.get("timestamp")
        try:
            parsed.append((_parse_timestamp(ts), record))
        except (ValueError, TypeError):
            logger.warning("Skipping record %s with unparseable timestamp %r", record.get("id"), ts)

    parsed.sort(key=lambda pair: pair[0])

    entries = []
    prev_date = None
    prev_dt = None
    anomaly_count = 0
    for dt, record in parsed:
        date_str = dt.date().isoformat()

        gap_note = ""
        if prev_dt is not None:
            gap_hours = (dt - prev_dt).total_seconds() / 3600
            if gap_hours > anomaly_gap_hours:
                anomaly_count += 1
                gap_note = f" [ANOMALY: {gap_hours:.1f}h gap since previous event]"
        prev_dt = dt

        if date_str != prev_date:
            entries.append((date_str, f"=== {date_str} ==="))
            prev_date = date_str

        entries.append((date_str, (
            f'[{record["id"]}] {record.get("timestamp")} {record.get("sender")}: '
            f'"{record.get("content")}"{gap_note}'
        )))

    lines = [line for date_str, line in entries if not date_filter or date_str == date_filter]
    if date_filter and not lines:
        return f"No records found on date {date_filter!r}."

    audit_log.log_event("timeline", {"record_count": len(parsed), "anomalies": anomaly_count})

    day_count = len({dt.date() for dt, _ in parsed})
    summary = (
        f"Timeline built from {len(parsed)} record(s) across {day_count} day(s), "
        f"{anomaly_count} anomaly(ies) flagged (gap > {anomaly_gap_hours}h)."
    )
    return "\n".join([summary] + lines)


def _compute_anomalies(parsed: list[tuple], anomaly_gap_hours: float) -> list[dict]:
    anomalies = []
    prev_dt, prev_record = None, None
    for dt, record in parsed:
        if prev_dt is not None:
            gap_hours = (dt - prev_dt).total_seconds() / 3600
            if gap_hours > anomaly_gap_hours:
                anomalies.append({
                    "record_id": record["id"],
                    "previous_record_id": prev_record["id"],
                    "gap_hours": gap_hours,
                    "timestamp": record.get("timestamp"),
                })
        prev_dt, prev_record = dt, record
    return anomalies


async def get_structured_anomalies(store_path: str, anomaly_gap_hours: float) -> list[dict]:
    """Structured equivalent of _timeline's ANOMALY annotations, for programmatic callers like risk_scoring_tool.

    NOTE: this computes gaps over the ENTIRE merged case store, sorted
    globally by timestamp across ALL cases — each record's immediate
    predecessor may belong to a different case. If two cases' records are
    interleaved in time, a genuine within-case gap can be invisible here
    because neither record's global neighbor is the other. Nothing in this
    project currently calls this global variant (risk_scoring_tool uses the
    case-scoped get_case_structured_anomalies below); it is kept only for
    backward compatibility / potential future whole-store callers.
    """
    store = _load_store(store_path)
    records = store["records"]
    if not records:
        return []
    parsed = []
    for record in records:
        ts = record.get("timestamp")
        try:
            parsed.append((_parse_timestamp(ts), record))
        except (ValueError, TypeError):
            continue
    parsed.sort(key=lambda pair: pair[0])
    return [{**a, "gap_hours": round(a["gap_hours"], 2)} for a in _compute_anomalies(parsed, anomaly_gap_hours)]


async def get_case_structured_anomalies(
    store_path: str, anomaly_gap_hours: float, record_ids: set[str]
) -> list[dict]:
    """
    Case-scoped variant of get_structured_anomalies: filters the case store
    down to only the records whose `id` is in `record_ids` BEFORE sorting
    chronologically and computing consecutive-pair gaps, rather than
    computing gaps globally and filtering the results afterward.

    This matters because a global sort's "consecutive pair" is not the same
    thing as a case's own consecutive pair when two cases' records are
    interleaved in time — filtering after the fact can silently miss a real
    within-case gap (the two same-case records were each other's actual
    neighbor in case-local time, but not in the global merged sort, so the
    global function never considered that pair as a candidate anomaly at
    all). Filtering to the case's own records first guarantees every
    consecutive pair considered here is a real same-case pair.
    """
    store = _load_store(store_path)
    records = [r for r in store["records"] if r.get("id") in record_ids]
    if not records:
        return []
    parsed = []
    for record in records:
        ts = record.get("timestamp")
        try:
            parsed.append((_parse_timestamp(ts), record))
        except (ValueError, TypeError):
            continue
    parsed.sort(key=lambda pair: pair[0])
    return [{**a, "gap_hours": round(a["gap_hours"], 2)} for a in _compute_anomalies(parsed, anomaly_gap_hours)]


@register_function(config_type=TimelineToolConfig, framework_wrappers=[LLMFrameworkEnum.LANGCHAIN])
async def timeline_tool_function(config: TimelineToolConfig, builder: Builder):

    async def _timeline_tool(date_filter: str = "") -> str:
        """
        Build a chronological timeline of every record in the shared case
        store, grouped by calendar date, flagging any gap between consecutive
        events that exceeds the configured anomaly threshold (default 48 hours).

        What it does: sorts all ingested messages by timestamp, prints them
        grouped under a date header, and marks any event that follows an
        unusually long silence since the previous one with an ANOMALY note
        showing the gap duration. A long gap can indicate a change of device,
        a burst of activity after going quiet, or another investigative lead.
        Anomalies are always computed against the full timeline even when a
        date filter narrows what's printed.

        Argument: `date_filter` is optional, in YYYY-MM-DD form. Leave it blank
        to see the whole timeline, or pass a date to see only that day's events.

        Return value: a summary line with the record/day/anomaly counts,
        followed by the (optionally date-filtered) ordered timeline.

        Use this tool to spot suspicious timing patterns across all ingested
        evidence, regardless of which source file each message came from.
        """
        return await _timeline(config.store_path, config.anomaly_gap_hours, date_filter)

    yield FunctionInfo.from_fn(
        _timeline_tool,
        description=(
            "Builds a chronological, date-grouped timeline of every record in the shared case store and "
            "flags any gap between consecutive events that exceeds the configured anomaly threshold."
        ),
    )
