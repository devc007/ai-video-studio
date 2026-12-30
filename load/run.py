#!/usr/bin/env python3
"""Load test in a separate copy of the stack (port 8091), with its own database.

Use: python3 load/run.py NAME --version v7 --workers 1 [--window 180] [--no-edge-limits]
It writes evidence/task4-NAME.json and removes the test stack at the end.
"""
import argparse
import json
import os
import platform
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8091
K6 = "grafana/k6:2.4.0"
parser = argparse.ArgumentParser()
parser.add_argument("name")
parser.add_argument("--version", required=True)
parser.add_argument("--workers", type=int, default=1)
parser.add_argument("--window", type=int, default=180)
parser.add_argument("--users", type=int, default=50)
parser.add_argument("--no-edge-limits", action="store_true")
args = parser.parse_args()

ENV = {**os.environ, "APP_VERSION": args.version, "HTTP_PORT": str(PORT),
       "EDGE_LIMITS": "off" if args.no_edge_limits else "on",
       "SIM_MIN_SECONDS": "30", "SIM_MAX_SECONDS": "90", "SIM_FAILURE_PERCENT": "0"}
COMPOSE = ["docker", "compose", "-p", "studio-load", "-f", "docker-compose.yml", "-f", "load/compose.yml"]


def run(*command, stdin=None, check=True):
    return subprocess.run(command, cwd=ROOT, env=ENV, check=check, capture_output=True, text=True, input=stdin).stdout


def sql(query):
    return run(*COMPOSE, "exec", "-T", "postgres", "psql", "-U", "studio_owner", "-d", "studio", "-At", "-c", query).strip()


def note(text):
    print(f"[{datetime.now():%H:%M:%S}] {text}", flush=True)


MAKE_USERS = f"""
import json
from studio import auth
users = []
for n in range({args.users}):
    email, password = f"load-{{n}}@example.test", "fictional-load-password"
    users.append({{"email": email, "password": password, "token": auth.token(auth.signup(email, password))}})
print(json.dumps(users))
"""
samples, stop = [], threading.Event()



def watch(began):
    """Every 3 seconds: the queue from the database, and the memory of the API."""
    api = run(*COMPOSE, "ps", "-q", "api").strip()
    while not stop.is_set():
        try:
            counts = json.loads(sql("SELECT coalesce(json_object_agg(status, n), '{}') FROM "
                                    "(SELECT status, count(*) n FROM jobs GROUP BY status) s"))
            stats = run("docker", "stats", "--no-stream", "--format", "{{.MemUsage}}|{{.CPUPerc}}", api, check=False)
            samples.append({"t": round(time.time() - began, 1), **counts, "api": stats.strip()})
        except (subprocess.CalledProcessError, ValueError):
            samples.append({"t": round(time.time() - began, 1), "error": "no sample"})
        stop.wait(1.5)


try:
    note(f"Start {args.version}, {args.workers} worker(s), edge limits {ENV['EDGE_LIMITS']}")
    run(*COMPOSE, "up", "-d", "--no-build", "--wait", "--scale", f"worker={args.workers}",
        "proxy", "worker", "reconciler", check=False)
    if args.no_edge_limits:  # count the requests above a limit, but reject nothing (v7 has no such switch)
        run(*COMPOSE, "exec", "-T", "proxy", "sh", "-c", "grep -q dry_run /tmp/limits.conf || "
            "echo 'limit_req_dry_run on;' >> /tmp/limits.conf; nginx -s reload")
    users = run(*COMPOSE, "exec", "-T", "api", "python", "-", stdin=MAKE_USERS)
    time.sleep(5)
    with tempfile.TemporaryDirectory() as data:
        os.chmod(data, 0o777)
        Path(data, "users.json").write_text(users)
        began = time.time()
        watcher = threading.Thread(target=watch, args=(began,))
        watcher.start()
        note(f"{args.users} users start")
        k6 = subprocess.run(
            ["docker", "run", "--rm", "--network", "host", "-v", f"{ROOT}/load:/load:ro", "-v", f"{data}:/data",
             "-e", f"SITE=http://127.0.0.1:{PORT}", "-e", f"WINDOW={args.window}", K6, "run", "--quiet",
             "--no-usage-report", "/load/users.js"], cwd=ROOT, capture_output=True, text=True)
        stop.set()
        watcher.join()
        if not Path(data, "k6.json").exists():
            raise SystemExit(f"k6 failed:\n{k6.stdout[-2000:]}{k6.stderr[-2000:]}")
        metrics = json.loads(Path(data, "k6.json").read_text())

    steps = {}
    for step in ("login", "create", "refresh", "burst"):
        codes = {code: int(metrics[key]["values"]["count"]) for code in ("200", "202", "402", "429", "500", "502", "503", "504", "0")
                 if (key := f"step_{step}{{status:{code}}}") in metrics and metrics[key]["values"]["count"]}
        time_ms = metrics.get(f"http_req_duration{{step:{step}}}", {}).get("values", {})
        steps[step] = {"status": codes, **{k: round(v) for k, v in time_ms.items()}}
    limit = args.window + 15
    first = "idempotency_key LIKE 'first-%'"
    jobs = json.loads(sql(f"""SELECT json_build_object(
        'created', count(*),
        'finished_in_window', count(*) FILTER (WHERE status = 'succeeded' AND finished_at < s.t0 + interval '{limit - 15} seconds'),
        'wait_seconds_median', round(percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM started_at - created_at))::numeric),
        'wait_seconds_max', round(max(extract(epoch FROM started_at - created_at))),
        'not_started', count(*) FILTER (WHERE started_at IS NULL))
        FROM jobs, (SELECT min(created_at) t0 FROM jobs) s WHERE {first}"""))
    api = run(*COMPOSE, "ps", "-aq", "api").strip()
    state = json.loads(run("docker", "inspect", api))[0]
    result = {
        "name": args.name, "date": datetime.now().astimezone().isoformat(timespec="seconds"),
        "settings": {"version": args.version, "workers": args.workers, "users": args.users,
                     "window_seconds": args.window, "edge_limits": ENV["EDGE_LIMITS"], "api_memory_limit": "1 GiB",
                     "job_seconds": "30-90"},
        "computer": {"system": platform.platform(), "cpu_threads": os.cpu_count(),
                     "docker": run("docker", "version", "--format", "{{.Server.Version}}").strip(),
                     "k6": run("docker", "run", "--rm", K6, "version").split()[1]},
        "steps": steps, "jobs": jobs,
        "api_restarts": state["RestartCount"],
        "api_memory_peak_mib_since_last_start": round(int(run(*COMPOSE, "exec", "-T", "api", "cat", "/sys/fs/cgroup/memory.peak")) / 2**20),
        "credit_mismatches": run(*COMPOSE, "logs", "reconciler").count("credit_mismatch"),
        "samples": samples,
    }
    (ROOT / "evidence" / f"task4-{args.name}.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "samples"}, indent=1))
    memory = [s["api"] for s in samples if s.get("api")]
    note(f"API memory samples: {memory[:6]} ... CPU and memory at the end: {memory[-3:]}")
finally:
    stop.set()
    run(*COMPOSE, "down", "-v", "--remove-orphans", check=False)
    note("Test stack removed")
