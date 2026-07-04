import asyncio
from anvesha_phase1.retrieval_tool import _retrieve, RetrievalToolConfig

async def main():
    config = RetrievalToolConfig(
        store_path="case_store.json",
        milvus_uri="http://localhost:19530",
        collection_name="anvesha_case_records",
        embedding_backend="local_minilm",
        embedding_dim=384,
        top_k=3
    )
    
    print("--- QUERY 1: invoices and wire transfers ---")
    res1 = await _retrieve("invoices and wire transfers", config)
    print(res1)
    
    print("\n--- QUERY 2: warehouse damage and shipping delays ---")
    res2 = await _retrieve("warehouse damage and shipping delays", config)
    print(res2)

if __name__ == "__main__":
    asyncio.run(main())
