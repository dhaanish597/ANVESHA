import hashlib
import json
import logging
import os
import uuid
from datetime import datetime
from datetime import timezone

from pydantic import Field

from nat.plugin_api import Builder
from nat.plugin_api import FunctionBaseConfig
from nat.plugin_api import FunctionInfo
from nat.plugin_api import LLMFrameworkEnum
from nat.plugin_api import register_function

from . import audit_log

logger = logging.getLogger(__name__)


class IngestionToolConfig(FunctionBaseConfig, name="ingestion_tool"):
    """
    Configuration for the ingestion tool, which loads raw case files into the shared case store.
    """
    store_path: str = Field(default="case_store.json", description="Path to the shared JSON case store.")


def _load_store(store_path: str) -> dict:
    """Load the shared case store from disk, or start a fresh empty store if none exists yet."""
    if os.path.exists(store_path):
        with open(store_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"records": []}


def _save_store(store_path: str, store: dict) -> None:
    """Persist the case store back to disk as pretty-printed JSON."""
    with open(store_path, "w", encoding="utf-8") as f:
        json.dump(store, f, indent=2)


async def _ingest(raw_file_path: str, store_path: str = "case_store.json") -> str:
    """
    Ingest a raw JSON file of chat-style messages into the shared case store.

    What it does: reads a file of exported chat messages and adds each one, as a
    permanent record, into the shared case store so it can later be searched by
    the retrieval tool. Nothing is overwritten — new messages are appended to
    whatever is already in the store.

    Argument: `raw_file_path` is the path to a JSON file containing a list of
    message objects, where each object has a "sender" (who wrote it), a
    "timestamp" (when it was sent), and a "text" (the message content).

    Return value: a one-line confirmation such as "Ingested 10 records from
    data/raw_case_1.json into case_store.json." telling the analyst how many
    messages were added and where. If the file cannot be found or read, a
    plain-language error string is returned instead — this tool never raises
    an exception back to the caller.

    Use this tool whenever new raw evidence (chat logs, message exports, etc.)
    needs to be added to the case before it can be searched or analyzed.
    """
    if not os.path.exists(raw_file_path):
        return f"Error: file not found: {raw_file_path}"

    try:
        with open(raw_file_path, "r", encoding="utf-8") as f:
            raw_messages = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        return f"Error: could not read {raw_file_path}: {e}"

    store = _load_store(store_path)

    ingested_at = datetime.now(timezone.utc).isoformat()
    source_file = os.path.basename(raw_file_path)

    added = 0
    for msg in raw_messages:
        record_id = uuid.uuid4().hex[:8]
        content = msg.get("text")
        record = {
            "@context": {
                "kb": "http://anvesha.local/kb#",
                "case": "https://ontology.caseontology.org/case/investigation/",
            },
            "@id": f"kb:{record_id}",
            "@type": "case:InvestigativeAction",
            "id": record_id,
            "sender": msg.get("sender"),
            "timestamp": msg.get("timestamp"),
            "content": content,
            "source_file": source_file,
            "ingested_at": ingested_at,
            "provenance_hash": hashlib.sha256((content or "").encode("utf-8")).hexdigest(),
        }
        if "attachment_hash" in msg:
            record["attachment_hash"] = msg["attachment_hash"]
        store["records"].append(record)
        added += 1

    _save_store(store_path, store)

    audit_log.log_event("ingestion", {"file": raw_file_path, "count": added})

    return f"Ingested {added} records from {raw_file_path} into {store_path}."


@register_function(config_type=IngestionToolConfig, framework_wrappers=[LLMFrameworkEnum.LANGCHAIN])
async def ingestion_tool_function(config: IngestionToolConfig, builder: Builder):

    async def _ingest_tool(raw_file_path: str) -> str:
        """
        Ingest a raw JSON file of chat-style messages into the shared case store.

        What it does: reads a file of exported chat messages and adds each one, as a
        permanent record, into the shared case store so it can later be searched by
        the retrieval tool. Nothing is overwritten — new messages are appended to
        whatever is already in the store.

        Argument: `raw_file_path` is the path to a JSON file containing a list of
        message objects, where each object has a "sender" (who wrote it), a
        "timestamp" (when it was sent), and a "text" (the message content).

        Return value: a one-line confirmation such as "Ingested 10 records from
        data/raw_case_1.json into case_store.json." telling the analyst how many
        messages were added and where. If the file cannot be found or read, a
        plain-language error string is returned instead — this tool never raises
        an exception back to the caller.

        Use this tool whenever new raw evidence (chat logs, message exports, etc.)
        needs to be added to the case before it can be searched or analyzed.
        """
        return await _ingest(raw_file_path, config.store_path)

    yield FunctionInfo.from_fn(
        _ingest_tool,
        description=(
            "Ingests a raw JSON file (a list of {sender, timestamp, text} message objects) "
            "into the shared case store, assigning each message a record id. Call this "
            "before running retrieval on new evidence."
        ),
    )
