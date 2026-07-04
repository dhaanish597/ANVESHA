import asyncio
import json
import hashlib
import os

from anvesha_phase1.ingestion_tool import _ingest

async def main():
    # Ingest data
    print("Ingesting...")
    res1 = await _ingest("data/raw_case_1.json", "case_store.json")
    print(res1)
    res2 = await _ingest("data/raw_case_2.json", "case_store.json")
    print(res2)
    
    # Load and verify
    with open("case_store.json", "r", encoding="utf-8") as f:
        store = json.load(f)
    
    records = store.get("records", [])
    print(f"Total records in store: {len(records)}")
    
    # Check 3 records
    for idx, rec in enumerate(records[:3]):
        content = rec.get("content", "")
        stored_hash = rec.get("provenance_hash")
        computed_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        match = stored_hash == computed_hash
        print(f"Record {idx+1} - ID: {rec.get('@id')}")
        print(f"  Content: {content[:50]}...")
        print(f"  Computed Hash: {computed_hash}")
        print(f"  Stored Hash:   {stored_hash}")
        print(f"  Match: {match}")
        print(f"  @id prefix: {rec.get('@id', '').split(':')[0]}:")

if __name__ == "__main__":
    asyncio.run(main())
