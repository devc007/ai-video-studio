#!/usr/bin/env python3
"""Repeats the fictional incident on this local stack and measures the detection time.

1. It replaces only the frontend with one that calls http://localhost:8000/api. It does
   not use deploy.sh, because the smoke test in deploy.sh would stop this version.
2. Fictional users sign up, but their Generate Video click goes to the wrong address.
3. It measures when each alert arrives, and then restores the frontend.
"""
import json
import re
import secrets
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = re.search(r"^HTTP_PORT=(\d+)", (ROOT / ".env").read_text(), re.M).group(1)
SITE = f"http://127.0.0.1:{PORT}"
WANTED = {"FrontendCannotReachApi", "UsersActiveButNoVideoRequests"}
LIMIT = 300  # the assignment permits five minutes


def compose(*args, files=()):
    return subprocess.run(["docker", "compose", *files, *args], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout


def post(url, body):
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=3) as response:
        return response.status


def alerts(status, since):
    found = {}
    for line in compose("logs", "--no-log-prefix", "--since", since, "alert-receiver").splitlines():
        entry = json.loads(line)
        if entry["event"] == "alert_received" and entry["status"] == status:
            found.setdefault(entry["alert"], datetime.fromisoformat(entry["time"]))
    return found


def note(text):
    print(f"[{(datetime.now(timezone.utc) - start).total_seconds():4.0f}s] {text}", flush=True)


def pending_or_firing():
    query = "ALERTS{alertname=~'" + "|".join(sorted(WANTED)) + "'} or studio_probe_success == 0"
    url = "http://127.0.0.1:9090/api/v1/query?" + urllib.parse.urlencode({"query": query})
    with urllib.request.urlopen(url, timeout=5) as response:
        return bool(json.load(response)["data"]["result"])


# A recent deployment can start an alert timer. Wait, or the measured time would be too short.
quiet_since = time.time()
while time.time() - quiet_since < 40:
    if pending_or_firing():
        quiet_since = time.time()
    time.sleep(5)
print("Before the test: the probe passes and no alert timer runs", flush=True)

start = datetime.now(timezone.utc)
signups = failed_clicks = 0
with tempfile.TemporaryDirectory() as folder:
    subprocess.run(["cp", "-r", f"{ROOT}/proxy", folder], check=True)
    script = Path(folder, "proxy/html/app.js")
    script.write_text(script.read_text().replace('const API = "/api"', 'const API = "http://localhost:8000/api"'))
    override = Path(folder, "bad.yml")
    override.write_text("services: {proxy: {image: 'ai-video-studio-proxy:incident-demo'}}\n")
    subprocess.run(["docker", "build", "-q", "-t", "ai-video-studio-proxy:incident-demo",
                    f"{folder}/proxy"], check=True, capture_output=True)
    try:
        compose("up", "-d", "--no-build", "--no-deps", "proxy",
                files=("-f", "docker-compose.yml", "-f", str(override)))
        start = datetime.now(timezone.utc)
        since = start.strftime("%Y-%m-%dT%H:%M:%SZ")
        note(f"The bad frontend is live ({datetime.now():%H:%M:%S})")
        time.sleep(3)
        with urllib.request.urlopen(f"{SITE}/app.js", timeout=5) as response:
            address = re.search(r'const API = "([^"]*)"', response.read().decode()).group(1)
        note(f"The live page calls {address}")
        seen = {}
        while time.time() - start.timestamp() < LIMIT + 30 and not WANTED <= seen.keys():
            post(f"{SITE}/api/signup", {"email": f"incident-{secrets.token_hex(6)}@example.test",
                                        "password": secrets.token_hex(12)})
            signups += 1
            try:
                post(f"{address}/generate", {"prompt": "fictional"})
            except (urllib.error.URLError, OSError):
                failed_clicks += 1
            for name, at in alerts("firing", since).items():
                if name not in seen:
                    seen[name] = (at - start).total_seconds()
                    note(f"ALERT {name} arrived after {seen[name]:.0f} s")
            time.sleep(5)
        note(f"{signups} sign-ups worked, {failed_clicks} Generate Video clicks failed")
        for name in sorted(WANTED):
            ok = seen.get(name, LIMIT + 1) <= LIMIT
            note(f"{'PASS' if ok else 'FAIL'}  {name} in less than 5 minutes")
    finally:
        restored = datetime.now(timezone.utc)
        compose("up", "-d", "--no-build", "--no-deps", "proxy")
        note("The good frontend is live again")

since = restored.strftime("%Y-%m-%dT%H:%M:%SZ")
while (datetime.now(timezone.utc) - restored).total_seconds() < 180:
    if "FrontendCannotReachApi" in alerts("resolved", since):
        note("RESOLVED message for FrontendCannotReachApi arrived")
        break
    time.sleep(5)
note("DONE")
