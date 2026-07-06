import asyncio
import json
import logging
import os
import re

from dotenv import load_dotenv
from pydantic import Field

from nat.plugin_api import Builder
from nat.plugin_api import FunctionBaseConfig
from nat.plugin_api import FunctionInfo
from nat.plugin_api import LLMFrameworkEnum
from nat.plugin_api import register_function

from . import audit_log

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[a-zA-Z0-9.-]+[a-zA-Z0-9]")
# Requires at least 7 digit characters (with optional spaces/hyphens/leading +)
# so short numeric tokens like invoice numbers don't get picked up as phones.
_PHONE_RE = re.compile(r"\+?\d[\d\-\s]{7,14}\d")


class CorrelationToolConfig(FunctionBaseConfig, name="correlation_tool"):
    """
    Configuration for the correlation tool, which extracts Person/Identifier
    entities from the case store and writes them into a Neo4j graph, surfacing
    any entity that bridges more than one source file.
    """
    store_path: str = Field(default="case_store.json", description="Path to the shared JSON case store.")
    neo4j_uri: str = Field(default="bolt://localhost:7687", description="Bolt URI of the Neo4j instance.")
    neo4j_user: str = Field(default="neo4j", description="Neo4j username.")
    # Deliberately no password field here: the password is read from the
    # NEO4J_PASSWORD environment variable (see .env.example) at call time so it
    # never has to live in config.yml.


def _load_store(store_path: str) -> dict:
    if os.path.exists(store_path):
        with open(store_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"records": []}

def _clean_identifier(val: str) -> str:
    val = val.strip()
    while val and not val[-1].isalnum():
        val = val[:-1]
    while val and not val[0].isalnum() and val[0] != '+':
        val = val[1:]
    return val

def _extract_identifiers(content: str) -> list[tuple[str, str]]:
    """Return (value, type) pairs for every phone number / email found in content."""
    content = content or ""
    identifiers = []
    email_spans = []
    for m in _EMAIL_RE.finditer(content):
        val = _clean_identifier(m.group(0))
        if val:
            identifiers.append((val, "email"))
        email_spans.append(m.span())

    for m in _PHONE_RE.finditer(content):
        span = m.span()
        # Skip phone-shaped matches that just overlap the digits of an email local-part.
        if any(span[0] < e_end and span[1] > e_start for e_start, e_end in email_spans):
            continue
        val = _clean_identifier(m.group(0))
        if val:
            identifiers.append((val, "phone"))

    return identifiers


def _write_graph_sync(uri: str, user: str, password: str, records: list[dict]) -> tuple[int, dict]:
    """
    Synchronous Neo4j write, run off the event loop via asyncio.to_thread.

    Returns (edges_written, bridges) where bridges maps ("Person"|"Identifier", value)
    to the sorted list of source_file values it was seen in, filtered to entities
    seen in more than one source file.
    """
    from neo4j import GraphDatabase

    driver = GraphDatabase.driver(uri, auth=(user, password))
    edges_written = 0
    source_files_by_entity: dict[tuple[str, str], set[str]] = {}

    try:
        with driver.session() as session:
            for record in records:
                sender = record.get("sender")
                source_file = record.get("source_file")
                record_id = record.get("id")

                if sender:
                    session.run("MERGE (:Person {name: $name})", name=sender)
                    source_files_by_entity.setdefault(("Person", sender), set()).add(source_file)

                for value, id_type in _extract_identifiers(record.get("content")):
                    session.run(
                        "MERGE (:Identifier {value: $value, type: $type})",
                        value=value,
                        type=id_type,
                    )
                    source_files_by_entity.setdefault(("Identifier", value), set()).add(source_file)

                    if sender:
                        session.run(
                            """
                            MATCH (p:Person {name: $name})
                            MATCH (i:Identifier {value: $value, type: $type})
                            MERGE (p)-[:USED {source_file: $source_file, record_id: $record_id}]->(i)
                            """,
                            name=sender,
                            value=value,
                            type=id_type,
                            source_file=source_file,
                            record_id=record_id,
                        )
                        edges_written += 1
    finally:
        driver.close()

    bridges = {key: sorted(files) for key, files in source_files_by_entity.items() if len(files) > 1}
    return edges_written, bridges


def _query_bridges_sync(uri: str, user: str, password: str) -> dict:
    """
    Read-only equivalent of _write_graph_sync's bridge computation — queries
    the existing graph instead of re-ingesting the case store. Requires
    correlation_tool to have already been run at least once so USED edges
    carrying source_file exist.

    Note: This query recovers bridges only via USED edges, which are created
    only when both a sender and an identifier appear in the same record. It
    cannot recover Person or Identifier bridges spanning multiple source files
    if the entities never co-occurred in any single record.
    """
    from neo4j import GraphDatabase

    driver = GraphDatabase.driver(uri, auth=(user, password))
    source_files_by_entity: dict[tuple[str, str], set[str]] = {}
    try:
        with driver.session() as session:
            result = session.run(
                """
                MATCH (p:Person)-[u:USED]->(i:Identifier)
                RETURN p.name AS person, i.value AS identifier, i.type AS id_type, u.source_file AS source_file
                """
            )
            for row in result:
                source_files_by_entity.setdefault(("Person", row["person"]), set()).add(row["source_file"])
                source_files_by_entity.setdefault(("Identifier", row["identifier"]), set()).add(row["source_file"])
    finally:
        driver.close()

    return {key: sorted(files) for key, files in source_files_by_entity.items() if len(files) > 1}


async def get_bridges(uri: str, user: str, password: str) -> dict:
    """
    Async-safe wrapper around _query_bridges_sync. Recovers bridges only via
    USED edges, which are created only when both a sender and an identifier
    appear in the same record. See _query_bridges_sync docstring for limitations.
    """
    return await asyncio.to_thread(_query_bridges_sync, uri, user, password)


async def _correlate(
    store_path: str,
    neo4j_uri: str,
    neo4j_user: str,
    neo4j_password: str,
    entity_filter: str = "",
) -> str:
    """
    Extract Person/Identifier entities from every record in the case store,
    write them into Neo4j (idempotently, via MERGE), and report any entity that
    bridges more than one source file — the cross-case correlation signal.

    If `entity_filter` is non-empty, the bridge report is narrowed to entities
    whose value contains it (case-insensitive); the graph write always covers
    every record regardless.
    """
    store = _load_store(store_path)
    records = store["records"]
    if not records:
        return "No records in the case store yet. Run ingestion_tool first."

    try:
        edges_written, bridges = await asyncio.to_thread(
            _write_graph_sync, neo4j_uri, neo4j_user, neo4j_password, records
        )
    except Exception as e:
        return (
            f"Error: could not write to Neo4j at {neo4j_uri}: {e}. "
            "Is the docker-compose Neo4j service running (docker compose up -d neo4j)?"
        )

    if entity_filter:
        needle = entity_filter.lower()
        bridges = {key: files for key, files in bridges.items() if needle in key[1].lower()}

    audit_log.log_event("correlation", {"edges_written": edges_written, "bridge_count": len(bridges)})

    if not bridges:
        return f"Correlation complete: {edges_written} edge(s) written to Neo4j. No cross-source-file entities found."

    lines = [
        f"Correlation complete: {edges_written} edge(s) written to Neo4j.",
        f"Cross-source-file bridges found ({len(bridges)}):",
    ]
    for (kind, value), files in bridges.items():
        lines.append(f"  {kind} {value!r} appears in: {', '.join(files)}")
    return "\n".join(lines)


@register_function(config_type=CorrelationToolConfig, framework_wrappers=[LLMFrameworkEnum.LANGCHAIN])
async def correlation_tool_function(config: CorrelationToolConfig, builder: Builder):

    async def _correlation_tool(entity_filter: str = "") -> str:
        """
        Extract Person and Identifier (phone/email) entities from every record
        in the shared case store and write them into the Neo4j knowledge graph.

        What it does: for each record, the sender becomes a Person node and any
        phone number or email address found in its content becomes an
        Identifier node, linked by a USED relationship carrying the source file
        and record id. Writes are idempotent (MERGE), so calling this again
        after new evidence is ingested is always safe. Afterwards, reports any
        Person or Identifier that appears in records from more than one source
        file — the signal that two separately-ingested cases are connected.

        Argument: `entity_filter` is optional. Leave it blank to see every
        cross-source-file bridge, or pass a name/phone/email substring to only
        see bridges involving that entity.

        Return value: a summary of how many graph edges were written, followed
        by a list of any cross-source-file entity bridges found. If Neo4j isn't
        reachable, a plain-language error string is returned instead.

        Use this tool after ingesting one or more case files to build/update the
        entity graph and check whether any person or contact detail links them.
        """
        # nat's CLI does not reliably load .env in every invocation context
        # (discovered in Task 16); load it defensively here so NEO4J_PASSWORD
        # doesn't silently resolve to an empty string under nat run/mcp serve.
        load_dotenv()
        neo4j_password = os.environ.get("NEO4J_PASSWORD", "")
        return await _correlate(
            config.store_path, config.neo4j_uri, config.neo4j_user, neo4j_password, entity_filter
        )

    yield FunctionInfo.from_fn(
        _correlation_tool,
        description=(
            "Extracts Person and Identifier (phone/email) entities from the shared case store, writes them "
            "into the Neo4j knowledge graph, and reports any entity that bridges more than one source file."
        ),
    )
