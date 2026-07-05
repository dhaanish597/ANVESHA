import asyncio
from anvesha_phase1.triage_tool import _triage, get_structured_flags

async def main():
    print("Running Triage Tool...")
    res = await _triage("case_store.json", "data/fake_media_manifest.json")
    print(res)

if __name__ == "__main__":
    asyncio.run(main())

    flags = asyncio.run(get_structured_flags("case_store.json", "data/fake_media_manifest.json"))
    assert flags, "expected at least one structured flag record"
    assert all("record_id" in f and "flag" in f and "human_gate_pending" in f for f in flags)
    assert all(f["flag"] in ("hash_match_escalation", "categorized") for f in flags)
    print(f"STRUCTURED FLAGS OK: {len(flags)} records, "
          f"{sum(1 for f in flags if f['flag']=='hash_match_escalation')} escalated")
