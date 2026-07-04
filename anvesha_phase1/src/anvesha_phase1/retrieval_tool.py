import json
import logging
import os

from pydantic import Field

from nat.plugin_api import Builder
from nat.plugin_api import FunctionBaseConfig
from nat.plugin_api import FunctionInfo
from nat.plugin_api import LLMFrameworkEnum
from nat.plugin_api import register_function

from . import audit_log

logger = logging.getLogger(__name__)


class RetrievalToolConfig(FunctionBaseConfig, name="retrieval_tool"):
    """
    Configuration for the retrieval tool, which searches the shared case store for matching records.
    """
    store_path: str = Field(default="case_store.json", description="Path to the shared JSON case store.")


def _load_store(store_path: str) -> dict:
    """Load the shared case store from disk, or start a fresh empty store if none exists yet."""
    if os.path.exists(store_path):
        with open(store_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"records": []}


async def _retrieve(query: str, store_path: str = "case_store.json") -> str:
    """
    Search the shared case store for records whose content matches the given query.

    What it does: splits the query into individual words, ignores very short
    words (under 3 letters, e.g. "of", "to"), and looks through every ingested
    message for any of the remaining words appearing anywhere in its text
    (not case-sensitive). It's a simple keyword lookup, not a smart semantic
    search — use it to find messages that mention a specific name, place,
    date, amount, or topic.

    Argument: `query` is a plain free-text search phrase, e.g. "wire transfer"
    or "Riverside Cafe".

    Return value: if matches are found, a line stating how many records matched,
    followed by one line per matching message showing its id, timestamp,
    sender, quoted content, and source file. If nothing matches, a plain
    sentence saying no records were found for that query — never an error
    or an exception.
    """
    store = _load_store(store_path)

    terms = [t.lower() for t in query.split() if len(t) >= 3]

    hits = []
    for record in store["records"]:
        content = (record.get("content") or "")
        content_lower = content.lower()
        if any(term in content_lower for term in terms):
            hits.append(record)

    audit_log.log_event("retrieval", {"query": query, "hits": len(hits)})

    if not hits:
        return f"No matching records found for query: {query!r}"

    lines = [f"Found {len(hits)} matching record(s):"]
    for record in hits:
        lines.append(
            f'[{record["id"]}] {record["timestamp"]} {record["sender"]}: '
            f'"{record["content"]}" (source: {record["source_file"]})'
        )
    return "\n".join(lines)


@register_function(config_type=RetrievalToolConfig, framework_wrappers=[LLMFrameworkEnum.LANGCHAIN])
async def retrieval_tool_function(config: RetrievalToolConfig, builder: Builder):

    async def _retrieve_tool(query: str) -> str:
        """
        Search the shared case store for records whose content matches the given query.

        What it does: splits the query into individual words, ignores very short
        words (under 3 letters, e.g. "of", "to"), and looks through every ingested
        message for any of the remaining words appearing anywhere in its text
        (not case-sensitive). It's a simple keyword lookup, not a smart semantic
        search — use it to find messages that mention a specific name, place,
        date, amount, or topic.

        Argument: `query` is a plain free-text search phrase, e.g. "wire transfer"
        or "Riverside Cafe".

        Return value: if matches are found, a line stating how many records matched,
        followed by one line per matching message showing its id, timestamp,
        sender, quoted content, and source file. If nothing matches, a plain
        sentence saying no records were found for that query — never an error
        or an exception.
        """
        return await _retrieve(query, config.store_path)

    yield FunctionInfo.from_fn(
        _retrieve_tool,
        description=(
            "Searches the shared case store for previously ingested messages matching a "
            "free-text query (name, keyword, date, etc.) and returns the matching records."
        ),
    )
