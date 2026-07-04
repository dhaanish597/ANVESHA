# ANVESHA — Phase 1 Status

## Deliverables

| Deliverable | Status |
|---|---|
| Delete placeholder `anvesha_phase1.py` | ✓ |
| `audit_log.py` (plain module, JSONL append) | ✓ |
| `ingestion_tool.py` (NAT tool, `nat.plugin_api` imports) | ✓ |
| `retrieval_tool.py` (NAT tool, `nat.plugin_api` imports) | ✓ |
| `register.py` rewritten | ✓ |
| `configs/config.yml` (root + `src/anvesha_phase1/configs/`) | ✓ |
| `data/raw_case_1.json` synthetic case | ✓ |
| `.gitignore` | ✓ |
| `.env.example` | ✓ |
| `pip install -e .` | ✓ |
| `nat run` shows `Number of Functions: 2` | ✓ |
| Unit test (no NAT/LLM) — all assertions pass | ✓ |
| End-to-end `nat run` agent turn with live LLM call | ✗ (`NVIDIA_API_KEY` not set in this environment) |

## Step 2 — Configuration Summary (from `nat run --config_file configs/config.yml --input "test"`)

```
Configuration Summary:
--------------------
Workflow Type: react_agent
Number of Functions: 2
Number of Function Groups: 0
Number of LLMs: 1
Number of Embedders: 0
Number of Memory: 0
Number of Object Stores: 0
Number of Retrievers: 0
Number of TTC Strategies: 0
Number of Authentication Providers: 0
```

Both tools registered correctly. The run then failed at the agent-invocation step with `[401] Unauthorized` because no `NVIDIA_API_KEY` is set in this environment — this is expected and does not indicate a registration problem.

## Step 3 — Unit test output (`data/raw_case_1.json` → ingest → retrieve, no NAT runtime, no LLM)

```
INGEST RESULT: Ingested 10 records from data/raw_case_1.json into case_store.json.
RETRIEVE RESULT (wire transfer):
 Found 5 matching record(s):
[85b5f762] 2026-03-02T09:25:00Z Priya Nair: "Can you double check before we approve the wire transfer? Something feels off." (source: raw_case_1.json)
[32b4e0c7] 2026-03-02T10:02:00Z Suresh Kannan: "I already flagged it to finance. They want us to hold the wire transfer until we verify the bank details." (source: raw_case_1.json)
[394c0083] 2026-03-02T14:47:00Z Suresh Kannan: "Just got off a call with the vendor's rep. He was pushing hard to close the wire transfer before Friday, March 6." (source: raw_case_1.json)
[2e019cb6] 2026-03-02T15:03:00Z Rohan Verma: "That urgency is suspicious. Real vendors don't usually rush a transfer like that." (source: raw_case_1.json)
[448d7b3f] 2026-03-03T08:30:00Z Suresh Kannan: "Update: the vendor's official line has no record of this invoice or the request for a wire transfer. Escalating to security." (source: raw_case_1.json)
RETRIEVE RESULT (no match):
 No matching records found for query: 'zzzznotarealterm'

ALL UNIT TESTS PASSED
```

All 9 assertions passed: ingestion returns a string containing "Ingested"; retrieval on "wire transfer" returns a string containing "Found"; retrieval on a nonsense term returns a string containing "No matching"; `case_store.json` exists with records containing all 6 required fields (`id`, `sender`, `timestamp`, `content`, `source_file`, `ingested_at`); `audit_log.jsonl` exists and is non-empty.

*Note: to make the tool logic testable outside the NAT runtime (the LLM-facing callables are closures nested inside an `async def ... (config, builder)` generator and can't be imported directly), the core logic of each tool was factored out into module-level `_load_store` / `_save_store` / `_ingest` / `_retrieve` functions. The NAT-registered closures are thin wrappers that call these with `config.store_path` bound in. Behavior and the LLM-facing single-argument signature are unchanged.*

## Phase 1 architecture

The orchestrator is a NAT `react_agent` backed by an NVIDIA NIM LLM (`nvidia/nemotron-3-nano-30b-a3b`) that reasons over natural-language requests and decides which tool to call and when, using each tool's docstring/description as its only guide. The **ingestion tool** reads a raw JSON file of chat-style messages and appends them as structured records into the case store; the **retrieval tool** does a case-insensitive keyword search over that same store and returns matching records. Both tools read and write the same flat JSON file (`case_store.json`) as their shared state, and both emit an audit trail entry to `audit_log.jsonl` on every call — so as long as ingestion runs before retrieval, evidence added in one turn is immediately searchable in the next, with a full record of every tool invocation.

## Phase 2 will add

- Triage agent
- Correlation agent
- Timeline agent
- Neo4j knowledge graph
- Milvus vector store
- MCP wrapping for each agent
- Real semantic search replacing keyword search in retrieval
