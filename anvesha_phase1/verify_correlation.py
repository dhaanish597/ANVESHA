import asyncio
import os
from anvesha_phase1.correlation_tool import _correlate
from dotenv import load_dotenv

async def main():
    load_dotenv()
    password = os.environ.get("NEO4J_PASSWORD", "change-me-anvesha")
    print(f"Using password: {password}")
    res = await _correlate(
        store_path="case_store.json",
        neo4j_uri="bolt://localhost:7687",
        neo4j_user="neo4j",
        neo4j_password=password
    )
    print(res)

if __name__ == "__main__":
    asyncio.run(main())
