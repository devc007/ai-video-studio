#!/usr/bin/env python3
"""Live proof for Tasks 1 and 2, on the running stack with the real 30-90 second jobs.

It kills all workers during two jobs, starts them again, and checks the jobs and credits.
It uses new fictional accounts. Run: python3 scripts/verify_live.py
"""
import http.cookiejar
import json
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = dict(line.split("=", 1) for line in (ROOT / ".env").read_text().splitlines()
           if "=" in line and not line.startswith("#"))
URL = f"http://127.0.0.1:{ENV['HTTP_PORT']}"
START = time.time()
failures = 0


def note(text):
    print(f"[{time.time() - START:5.0f}s] {text}", flush=True)


def check(name, ok, detail=""):
    global failures
    failures += not ok
    note(f"{'PASS' if ok else 'FAIL'}  {name}{' | ' + str(detail) if detail != '' else ''}")


def compose(*args):
    return subprocess.run(["docker", "compose", *args], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout


def sql(query):
    return compose("exec", "-T", "postgres", "psql", "-U", "studio_owner", "-d", "studio",
                   "-At", "-F", " ", "-c", query).strip()


class Client:
    def __init__(self, account=True):
        self.http = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        if account:
            self.call("/signup", {"email": f"verify-{secrets.token_hex(6)}@example.test",
                                  "password": secrets.token_hex(16)})

    def call(self, path, body=None, key=None):
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Idempotency-Key"] = key
        request = urllib.request.Request(f"{URL}/api{path}", headers=headers,
                                         data=json.dumps(body).encode() if body else None)
        try:
            with self.http.open(request, timeout=15) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, None

    def wait(self, job_id, statuses, seconds):
        end = time.time() + seconds
        while time.time() < end:
            job = self.call(f"/jobs/{job_id}")[1]
            if job["status"] in statuses:
                break
            time.sleep(1)
        return job


def port_open(port):
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


# Networking
check("Public proxy port is open", port_open(int(ENV["HTTP_PORT"])), ENV["HTTP_PORT"])
for name, port in (("Postgres", 5432), ("Redis", 6379), ("API", 8000)):
    check(f"{name} is not reachable from localhost", not port_open(port), port)
check("A request without a session is rejected", Client(account=False).call("/jobs")[0] == 401, 401)

# Create two jobs. One is normal, and one has an error that must not be retried.
compose("up", "-d", "--no-build", "--no-recreate", "--scale", "worker=2", "worker")
alice, bilal = Client(), Client()
key = secrets.token_hex(16)
begin = time.time()
_, first = alice.call("/generate", {"prompt": "fictional blue lamp"}, key)
elapsed = time.time() - begin
check("Generate returns a job ID in less than 1 second", elapsed < 1, f"{elapsed * 1000:.0f} ms")
_, second = alice.call("/generate", {"prompt": "fictional blue lamp"}, key)
check("A second click with the same key makes no new job", first["job_id"] == second["job_id"])
_, bad = bilal.call("/generate", {"prompt": "[invalid] fictional chair"}, secrets.token_hex(16))
job, other = first["job_id"], bad["job_id"]
check("Another user cannot read the job", bilal.call(f"/jobs/{job}")[0] == 404, 404)

for client, job_id in ((alice, job), (bilal, other)):
    client.wait(job_id, ("running",), 40)
time.sleep(3)
ATTEMPT = "SELECT provider_job_id FROM generation_attempts WHERE job_id = '{}'"
before = sql(ATTEMPT.format(job))
check("Both jobs run", alice.call(f"/jobs/{job}")[1]["status"] == "running"
      and bilal.call(f"/jobs/{other}")[1]["status"] == "running")

note("KILL  docker compose kill -s SIGKILL worker")
compose("kill", "-s", "SIGKILL", "worker")
me = alice.call("/me")[1]
check("The credit stays reserved while no worker runs", (me["available"], me["reserved"]) == (9, 1), me)
compose("up", "-d", "--no-build", "--scale", "worker=2", "worker")
note("START workers again")

done = alice.wait(job, ("succeeded", "failed"), 200)
check("The interrupted job succeeds", done["status"] == "succeeded", done["status"])
recoveries = sql(f"SELECT recoveries FROM jobs WHERE id = '{job}'")
check("The reconciler recovered it", int(recoveries) >= 1, f"recoveries={recoveries}")
check("The worker continued the same provider job, so there is no second cost",
      sql(ATTEMPT.format(job)) == before, before)
me = alice.call("/me")[1]
check("Success charged exactly 1 credit", (me["available"], me["reserved"]) == (9, 0), me)
done = bilal.wait(other, ("succeeded", "failed"), 200)
me = bilal.call("/me")[1]
check("The failed job charged 0 credits", done["status"] == "failed"
      and (me["available"], me["reserved"]) == (10, 0), me)
for name, job_id in (("Interrupted job", job), ("Failed job", other)):
    note(f"      {name} ledger: " + sql(
        f"SELECT string_agg(entry_type, ' -> ' ORDER BY id) FROM credit_ledger WHERE job_id = '{job_id}'"))

note(f"TRACE of job {job} in the JSON logs")
for line in compose("logs", "--no-log-prefix", "--since", "10m", "api", "worker", "reconciler").splitlines():
    if job in line and "http_request" not in line:
        entry = json.loads(line)
        note(f"      {entry['time'][11:19]} {entry['service']:<10} {entry['event']} "
             f"request_id={entry.get('request_id', '')[:8]}")

compose("up", "-d", "--no-build", "--scale", "worker=1", "worker")
note("ALL CHECKS PASSED" if not failures else f"{failures} CHECKS FAILED")
sys.exit(1 if failures else 0)
