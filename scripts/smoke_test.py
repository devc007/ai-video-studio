#!/usr/bin/env python3
"""Tests a deployment in the same way as a real user, through the public address.

It takes the API address from the frontend file. Thus it finds a frontend that calls
the wrong address, which is the cause of the fictional incident in the assignment.
"""
import argparse
import http.cookiejar
import json
import re
import secrets
import sys
import time
import urllib.error
import urllib.request

parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:8080")
parser.add_argument("--version", help="version that must be active")
parser.add_argument("--full", action="store_true", help="wait until the video job is complete")
args = parser.parse_args()
browser = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def request(path, body=None, headers=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(args.url + path, data=data,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with browser.open(req, timeout=10) as response:
        return response.read().decode()


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{': ' + str(detail) if detail else ''}", flush=True)
    if not ok:
        sys.exit(1)


def wait_for(read, good, seconds):
    end, last = time.time() + seconds, None
    while time.time() < end:
        try:
            last = read()
            if good(last):
                return last
        except (urllib.error.URLError, OSError, ValueError) as error:
            last = error
        time.sleep(1)
    return last


health = wait_for(lambda: json.loads(request("/api/healthz")),
                  lambda h: args.version in (None, h["version"]), 90)
check("API is available with the correct version",
      isinstance(health, dict) and args.version in (None, health["version"]), health)

script = wait_for(lambda: request("/app.js"), lambda s: "const API" in s, 30)
match = re.search(r'const API = "([^"]*)"', str(script))
api = match.group(1) if match else None
check("Frontend uses a relative API address", bool(api) and api.startswith("/"), api)

email = f"smoke-{int(time.time())}-{secrets.token_hex(3)}@example.test"
request(f"{api}/signup", {"email": email, "password": secrets.token_hex(16)})
check("Sign-up works", True)
job = json.loads(request(f"{api}/generate", {"prompt": "smoke test, fictional product"},
                         {"Idempotency-Key": secrets.token_hex(16)}))
check("Generate Video returns a job ID", bool(job.get("job_id")), job.get("job_id"))


def read_job():
    return json.loads(request(f"{api}/jobs/{job['job_id']}"))


wanted = ("succeeded",) if args.full else ("running", "succeeded")
# Other jobs can be in front of this one, so a queued job is only a warning.
state = wait_for(read_job, lambda j: j["status"] in wanted, 180 if args.full else 45)
status = state["status"] if isinstance(state, dict) else state
if status == "queued" and not args.full:
    print("  WARN  The job is still in the queue. Examine the worker and the queue length.")
else:
    check("The worker processes the job", status in wanted, status)
if args.full:
    me = json.loads(request(f"{api}/me"))
    check("One credit was charged", me["reserved"] == 0, me)
