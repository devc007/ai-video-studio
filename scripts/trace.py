#!/usr/bin/env python3
"""Shows one user journey through all services, in time order.

Use: python3 scripts/trace.py <job ID or request ID>
It reads the Docker logs, so it finds only entries from the containers that exist now.
"""
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

if len(sys.argv) != 2:
    sys.exit(__doc__)
wanted = sys.argv[1]
output = subprocess.run(
    ["docker", "compose", "logs", "--no-log-prefix", "--no-color", "proxy", "api", "worker", "reconciler"],
    cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True, check=True).stdout
entries = []
for line in output.splitlines():
    try:
        entry = json.loads(line)
        entry["at"] = datetime.fromisoformat(entry["time"])
        entries.append(entry)
    except (ValueError, KeyError, TypeError):
        continue

# job_created has both IDs. Thus one ID finds the other one.
ids = {wanted}
for entry in entries:
    pair = {entry.get("job_id"), entry.get("request_id")}
    if entry["event"] == "job_created" and pair & {wanted}:
        ids |= pair
found = sorted((e for e in entries if {e.get("job_id"), e.get("request_id")} & ids), key=lambda e: e["at"])
if not found:
    sys.exit(f"No log entries for {wanted}")
hidden = {"time", "at", "level", "service", "event", "job_id", "request_id", "user_agent"}
for e in found:
    details = " ".join(f"{k}={v}" for k, v in e.items() if k not in hidden and v is not None)
    print(f"{e['at'].astimezone():%H:%M:%S} {e['service']:<10} {e['level']:<7} {e['event']:<14} {details}")
