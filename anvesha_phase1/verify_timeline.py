import asyncio
import re
from datetime import datetime
from anvesha_phase1.timeline_tool import _timeline

async def main():
    # Run with default gap 48
    print("=== Default Gap (48) ===")
    out_48 = await _timeline("case_store.json", 48.0)
    print(out_48)
    
    # Assert sorted
    lines = out_48.split('\n')
    timestamps = []
    for line in lines:
        if line.startswith("[kb:"):
            # format: [kb:id] 2026-03-02T09:14:00Z sender: "..."
            match = re.search(r"\] (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)", line)
            if match:
                timestamps.append(datetime.fromisoformat(match.group(1).replace("Z", "+00:00")))
    
    is_sorted = all(timestamps[i] <= timestamps[i+1] for i in range(len(timestamps)-1))
    print(f"Programmatic sort assertion passed? {is_sorted}")
    
    # Count anomalies
    anomalies_48 = len([L for L in lines if "ANOMALY" in L])
    print(f"Anomalies found with gap 48: {anomalies_48}")

    print("\n=== Small Gap (1.0) ===")
    out_1 = await _timeline("case_store.json", 1.0)
    anomalies_1 = len([L for L in out_1.split('\n') if "ANOMALY" in L])
    print(f"Anomalies found with gap 1.0: {anomalies_1}")

if __name__ == "__main__":
    asyncio.run(main())
