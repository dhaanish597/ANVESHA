import asyncio
from anvesha_phase1.triage_tool import _triage

async def main():
    print("Running Triage Tool...")
    res = await _triage("case_store.json", "data/fake_media_manifest.json")
    print(res)

if __name__ == "__main__":
    asyncio.run(main())
