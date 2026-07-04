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

# Cache loaded embedding models across calls within a process; loading a
# sentence-transformers model is expensive and the tool may be called many
# times in one session.
_EMBEDDER_CACHE: dict[str, object] = {}


class RetrievalToolConfig(FunctionBaseConfig, name="retrieval_tool"):
    """
    Configuration for the retrieval tool, which does semantic vector search
    over the shared case store using Milvus.
    """
    store_path: str = Field(default="case_store.json", description="Path to the shared JSON case store.")
    milvus_uri: str = Field(
        default="http://localhost:19530",
        description=(
            "Milvus connection URI. Defaults to the standalone Milvus service from docker-compose.yml. "
            "Milvus Lite (embedded, pure-Python, no Docker) is a legitimate lighter-weight fallback for a "
            "hackathon demo if the standalone stack proves too heavy to run reliably during judging — point "
            "this at a local file path (e.g. './milvus_lite.db') instead of a server URI to use it, rather "
            "than silently switching the code over."
        ),
    )
    collection_name: str = Field(default="anvesha_case_records", description="Milvus collection name.")
    embedding_backend: str = Field(
        default="local_minilm",
        description=(
            "Which embedding backend to use. 'local_minilm' runs "
            "sentence-transformers/all-MiniLM-L6-v2 locally, offline, with no API key. This is the seam for "
            "swapping in a NeMo Retriever NIM embedding model later: add a new branch in _embed_texts() for "
            "it (e.g. 'nim_embedqa') without changing any calling code."
        ),
    )
    embedding_dim: int = Field(default=384, description="Dimensionality of the configured embedding backend.")
    top_k: int = Field(default=5, description="Maximum number of matching records to return.")


def _load_store(store_path: str) -> dict:
    if os.path.exists(store_path):
        with open(store_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"records": []}


def _get_local_minilm():
    if "local_minilm" not in _EMBEDDER_CACHE:
        from sentence_transformers import SentenceTransformer
        _EMBEDDER_CACHE["local_minilm"] = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
    return _EMBEDDER_CACHE["local_minilm"]


def _embed_texts(backend: str, texts: list[str]) -> list[list[float]]:
    if backend == "local_minilm":
        model = _get_local_minilm()
        return model.encode(list(texts), normalize_embeddings=True).tolist()

    # --- Seam for a NeMo Retriever NIM embedding backend ---
    # elif backend == "nim_embedqa":
    #     return await call a NeMo Retriever embedding NIM here, returning
    #     vectors of length matching config.embedding_dim.
    raise ValueError(f"Unknown embedding_backend: {backend!r}")


def _get_milvus_client(uri: str):
    from pymilvus import MilvusClient
    return MilvusClient(uri=uri)


def _ensure_collection(client, collection_name: str, dim: int) -> None:
    if not client.has_collection(collection_name):
        client.create_collection(
            collection_name=collection_name,
            dimension=dim,
            primary_field_name="record_id",
            id_type="string",
            max_length=64,
            vector_field_name="vector",
            metric_type="COSINE",
            auto_id=False,
            enable_dynamic_field=True,
        )


def _sync_store_to_milvus(client, collection_name: str, records: list[dict], embedding_backend: str) -> None:
    """
    Re-embed and upsert every record on each call. Upserts are idempotent (keyed
    on record_id), so this is correct even though it re-embeds unchanged
    records; for a case store of hackathon-demo size this is simple and cheap
    enough to not bother with incremental sync tracking.
    """
    texts = [record.get("content") or "" for record in records]
    vectors = _embed_texts(embedding_backend, texts)

    data = []
    for record, vector in zip(records, vectors):
        data.append({
            "record_id": record["id"],
            "vector": vector,
            "content": record.get("content"),
            "sender": record.get("sender"),
            "timestamp": record.get("timestamp"),
            "source_file": record.get("source_file"),
        })
    client.upsert(collection_name=collection_name, data=data)
    # Flush so freshly upserted records are immediately searchable — without
    # this, a search run right after an upsert can miss just-written rows.
    client.flush(collection_name=collection_name)


async def _retrieve(query: str, config: RetrievalToolConfig) -> str:
    """
    Embed the query and search Milvus for the most semantically similar
    records in the shared case store.
    """
    store = _load_store(config.store_path)
    records = store["records"]
    if not records:
        return "No records in the case store yet. Run ingestion_tool first."

    try:
        client = _get_milvus_client(config.milvus_uri)
        _ensure_collection(client, config.collection_name, config.embedding_dim)
        _sync_store_to_milvus(client, config.collection_name, records, config.embedding_backend)

        query_vector = _embed_texts(config.embedding_backend, [query])[0]
        results = client.search(
            collection_name=config.collection_name,
            data=[query_vector],
            limit=config.top_k,
            output_fields=["record_id", "content", "sender", "timestamp", "source_file"],
            consistency_level="Strong",
        )
    except Exception as e:
        return (
            f"Error: could not complete vector search against Milvus at {config.milvus_uri}: {e}. "
            "Is the docker-compose Milvus stack running (docker compose up -d)?"
        )

    hits = results[0] if results else []

    audit_log.log_event("retrieval", {"query": query, "hits": len(hits)})

    if not hits:
        return f"No matching records found for query: {query!r}"

    lines = [f"Found {len(hits)} matching record(s):"]
    for hit in hits:
        entity = hit.get("entity", hit)
        distance = hit.get("distance", 0.0)
        lines.append(
            f'[{entity["record_id"]}] {entity["timestamp"]} {entity["sender"]}: '
            f'"{entity["content"]}" (source: {entity["source_file"]}, score={distance:.3f})'
        )
    return "\n".join(lines)


@register_function(config_type=RetrievalToolConfig, framework_wrappers=[LLMFrameworkEnum.LANGCHAIN])
async def retrieval_tool_function(config: RetrievalToolConfig, builder: Builder):

    async def _retrieve_tool(query: str) -> str:
        """
        Semantically search the shared case store for records matching the
        given query, using vector similarity rather than exact keyword
        matching.

        What it does: embeds the query with the configured embedding backend
        (a local offline model by default), searches a Milvus collection of
        every ingested message's embedding, and returns the closest matches.
        Because it's semantic, it can surface relevant messages that don't
        share exact words with the query — use it to find messages about a
        name, place, date, amount, or topic, including paraphrases.

        Argument: `query` is a plain free-text search phrase, e.g. "wire
        transfer" or "shipment discrepancy".

        Return value: if matches are found, a line stating how many records
        matched, followed by one line per matching message showing its id,
        timestamp, sender, quoted content, source file, and similarity score.
        If nothing matches, a plain sentence saying no records were found. If
        Milvus can't be reached, a plain-language error string is returned
        instead — this tool never raises an exception back to the caller.
        """
        return await _retrieve(query, config)

    yield FunctionInfo.from_fn(
        _retrieve_tool,
        description=(
            "Semantically searches the shared case store (via Milvus vector search) for previously ingested "
            "messages matching a free-text query and returns the matching records with provenance."
        ),
    )
