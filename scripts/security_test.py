#!/usr/bin/env python3
"""Security test of this application only, on this machine only.

PASS = the control works. FAIL = a weakness. N/A = this version does not have the feature.
Use: python3 scripts/security_test.py
"""
import base64
import json
import re
import secrets
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from studio_client import Client

ROOT = Path(__file__).resolve().parent.parent
PORT = re.search(r"^HTTP_PORT=(\d+)", (ROOT / ".env").read_text(), re.M).group(1)
SITE = f"http://127.0.0.1:{PORT}"
results = []


def check(number, name, ok, evidence):
    state = "N/A " if ok is None else "PASS" if ok else "FAIL"
    results.append(state)
    print(f"{state}  {number}  {name}\n            {evidence}", flush=True)


def docker(*args, stdin=None):
    done = subprocess.run(["docker", "compose", *args], cwd=ROOT, capture_output=True, text=True, input=stdin)
    return (done.stdout + done.stderr).strip()


def database_url(service, *names):
    for name in names:
        value = docker("exec", "-T", service, "printenv", name)
        if value.startswith("postgresql://"):
            return value


def sql(url, query):
    """Runs a query with the database login of one service."""
    lines = docker("exec", "-T", "postgres", "psql", url.replace("@postgres:", "@127.0.0.1:"),
                   "-At", "-c", query).splitlines()
    return next((line for line in lines if "ERROR" in line), lines[-1])


def b64(data):
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


version = Client(SITE).call("/healthz")[1]["version"]
print(f"Target {SITE}, version {version}, {time.strftime('%Y-%m-%d %H:%M:%S %Z')}\n")
alice, bilal = Client(SITE).signup("sec-alice"), Client(SITE).signup("sec-bilal")
job = alice.generate("fictional secret product")[1]["job_id"]

print("--- Access control")
status = bilal.call(f"/jobs/{job}")[0]
listed = bilal.call("/jobs")[1]
check("A1", "A user cannot read the job of another user", status == 404 and listed == [],
      f"other user: {status}, owner: {alice.call(f'/jobs/{job}')[0]}, other user's list: {listed}")
anonymous = Client(SITE)
codes = {path: anonymous.call(path)[0] for path in ("/me", "/jobs", f"/jobs/{job}", "/templates", "/admin/overview")}
check("A2", "Private routes need a login", all(code in (401, 404) for code in codes.values()), codes)

token = next(cookie.value for cookie in alice.jar if cookie.name == "session")
header, payload, signature = token.split(".")
claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
other = {**claims, "sub": "00000000-0000-0000-0000-000000000001"}
forged = {"no algorithm": f"{b64({'alg': 'none', 'typ': 'JWT'})}.{payload}.",
          "changed user": f"{header}.{b64(other)}.{signature}",
          "empty signature": f"{header}.{payload}."}
codes = {name: Client(SITE).call("/me", headers={"Cookie": f"session={value}"})[0] for name, value in forged.items()}
check("A3", "Forged session tokens are rejected", set(codes.values()) == {401}, codes)

leaver = Client(SITE).signup("sec-leaver")
stolen = next(cookie.value for cookie in leaver.jar if cookie.name == "session")
leaver.call("/logout", {}, method="POST")
status = Client(SITE).call("/me", headers={"Cookie": f"session={stolen}"})[0]
check("A4", "A copied session does not work after logout", status == 401, f"GET /api/me after logout: {status}")
status = alice.call("/admin/overview")[0]
check("A5", "A normal user cannot use admin functions", None if status == 404 else status == 403, f"status {status}")

print("--- Database permissions")
api_db = database_url("api", "API_DATABASE_URL", "DATABASE_URL")
worker_db = database_url("worker", "WORKER_DATABASE_URL", "DATABASE_URL")
rows = sql(api_db, "SELECT count(*) FROM jobs")
check("D1", "Row Level Security: the API login sees no jobs without a user", rows == "0", f"visible jobs: {rows}")
alice_id = claims["sub"]
rows = sql(api_db, f"BEGIN; SET LOCAL app.user_id = '{alice_id}'; "
                   f"SELECT count(*) || ' own, ' || count(*) FILTER (WHERE user_id <> '{alice_id}') || ' other' FROM jobs")
check("D2", "With a user, the API login sees only the jobs of that user", rows == "1 own, 0 other", rows)
answer = sql(api_db, "SELECT count(password_hash) FROM users")
check("D3", "The API login cannot read the password table", "permission denied" in answer, answer)
answer = sql(worker_db, "SELECT count(password_hash) FROM users")
check("D4", "The worker login cannot read the password table", "permission denied" in answer, answer)
answer = sql(api_db, "SELECT count(internal_prompt) FROM templates")
check("D5", "The API login cannot read the internal prompts",
      None if "does not exist" in answer else "permission denied" in answer, answer)

print("--- Queue and files")
code = """
from studio import queueing
import time
job = queueing.queue().enqueue('platform.node')
for _ in range(300):  # up to 150 s, because each worker can be busy with a 90 s job
    time.sleep(0.5)
    if job.get_status(refresh=True) in ('finished', 'failed'): break
print(job.get_status())
"""
state = docker("exec", "-T", "api", "python", "-", stdin=code).splitlines()[-1]
check("Q1", "The worker refuses a function that is not on its list", "failed" in state.lower(),
      f"platform.node (harmless) in the queue: {state}")
end = time.time() + 100
while time.time() < end and alice.call(f"/jobs/{job}")[1]["status"] in ("queued", "running"):
    time.sleep(1)
owner, other, nobody = (client.call(f"/jobs/{job}/video")[0] for client in (alice, bilal, anonymous))
check("Q2", "Only the owner can download a video", None if owner == 404 else (owner, other, nobody) == (200, 404, 401),
      f"owner: {owner}, other user: {other}, no login: {nobody}")

print("--- Exposed information")
static = "".join(anonymous.raw(path)[2] for path in ("/", "/app.js", "/style.css"))
patterns = {"key or token": r"AKIA[0-9A-Z]{16}|eyJ[\w-]{10,}\.|-----BEGIN|sk-[\w-]{20,}|[0-9a-f]{64}",
            "internal address": r"localhost|127\.0\.0\.1|postgres:|redis:|:9100|:8000",
            "internal names": r"internal_prompt|password_hash|provider_cost|JWT_SECRET"}
found = {name: re.findall(pattern, static) for name, pattern in patterns.items() if re.search(pattern, static)}
check("E1", "The frontend files contain no secrets or internal addresses", not found,
      f"{len(static)} characters examined, found: {found or 'nothing'}")
replies = json.dumps([alice.call(path)[1] for path in ("/me", "/jobs", f"/jobs/{job}", "/templates")])
leaked = re.findall(patterns["internal names"] + "|request_id|lease_token|provider_job_id", replies)
check("E2", "API replies contain no internal fields", not leaked, f"found: {leaked or 'nothing'}")
short = "short-pw"
reply = anonymous.raw("/api/login", {"email": "x@example.test", "password": short})[2]
check("E3", "Validation errors do not repeat the password", short not in reply, reply[:150])
codes = {path: anonymous.raw(path)[0] for path in ("/.env", "/.git/config", "/metrics", "/wp-login.php", "/docs")}
check("E4", "Paths that do not exist are not answered with 200", 200 not in codes.values(), codes)
headers = alice.raw("/api/me")[1]
wanted = {"Content-Security-Policy": "default-src 'self'", "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
missing = [name for name, value in wanted.items() if value not in (headers.get(name) or "")]
check("E5", "API replies have security headers and are not cached", not missing, f"missing: {missing or 'nothing'}")
ports = {name: socket.socket().connect_ex(("127.0.0.1", port)) == 0
         for name, port in (("API", 8000), ("metrics", 9100), ("Postgres", 5432), ("Redis", 6379))}
check("E6", "Internal services have no open port", not any(ports.values()), ports)

print("--- Edge and abuse controls (last, because they start the rate limits)")
body = {"email": f"bot-{secrets.token_hex(5)}@example.test", "password": "fictional-password"}
status = anonymous.call("/signup", body)[0]
check("L1", "Sign-up without the bot challenge is rejected", status in (400, 403, 422), f"status {status}")
codes = {agent: Client(SITE, agent=agent).call("/healthz")[0] for agent in ("Scrapy/2.11", "GPTBot/1.2", "sqlmap/1.8")}
check("L2", "Declared scrapers and scanners are blocked", set(codes.values()) == {403}, codes)


def count(codes):
    return {code: codes.count(code) for code in sorted(set(codes))}


with ThreadPoolExecutor(20) as pool:
    codes = list(pool.map(lambda _: alice.call("/me")[0], range(300)))
check("L3", "A burst of 300 requests from one client is limited", codes.count(429) > 100, count(codes))
time.sleep(5)
codes = [anonymous.call("/login", {"email": bilal.email, "password": "wrong-password-0"})[0] for _ in range(30)]
check("L4", "30 wrong passwords for one account are stopped", codes.count(429) >= 10, count(codes))

print(f"\nRESULT  {results.count('PASS')} pass, {results.count('FAIL')} fail, {results.count('N/A ')} not applicable")
sys.exit(1 if "FAIL" in results else 0)
