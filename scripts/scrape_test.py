#!/usr/bin/env python3
"""Controlled scraping test against our own demo content, on this machine only.

It copies the 120 fictional templates in four ways, first with the controls off and then on.
Use: python3 scripts/scrape_test.py
"""
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from studio_client import Client

ROOT = Path(__file__).resolve().parent.parent
PORT = re.search(r"^HTTP_PORT=(\d+)", (ROOT / ".env").read_text(), re.M).group(1)
SITE = f"http://127.0.0.1:{PORT}"
BROWSER = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/140.0 Safari/537.36"
TOTAL, PAGES = 120, 10


def controls(on):
    env = os.environ if on else {**os.environ, "EDGE_LIMITS": "off", "TEMPLATES_PER_HOUR": "0"}
    subprocess.run(["docker", "compose", "up", "-d", "--no-build", "proxy", "api", "edge-metrics"],
                   cwd=ROOT, env=env, check=True, capture_output=True)
    for _ in range(60):
        try:
            if Client(SITE).call("/healthz")[0] == 200:
                return
        except OSError:
            pass
        time.sleep(1)


def copy(client, pages=range(1, PAGES + 1)):
    """Reads the pages one after the other. Returns the template IDs and the status codes."""
    found, codes = set(), []
    for page in pages:
        status, data = client.call(f"/templates?page={page}")
        codes.append(status)
        if status == 200:
            found |= {item["id"] for item in data["items"]}
    return found, codes


def tally(codes):
    return ", ".join(f"{codes.count(code)} x {code}" for code in sorted(set(codes)))


def report(name, result):
    print(f"  {name:<44} {result}", flush=True)


def scenarios():
    user = Client(SITE, agent=BROWSER).signup("scrape")
    user.agent = "Scrapy/2.11 (+https://scrapy.org)"
    found, codes = copy(user)
    report("1. Honest scraper (says 'Scrapy')", f"{len(found):>3} of {TOTAL} templates   {tally(codes)}")

    user = Client(SITE, agent=BROWSER).signup("scrape")
    start = time.time()
    found, codes = copy(user)
    report("2. Bot that says it is Chrome, one account",
           f"{len(found):>3} of {TOTAL} templates   {tally(codes)}   {time.time() - start:.1f} s")

    start = time.time()
    with ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(lambda _: user.call("/me")[0], range(400)))
    report("3. Flood: 400 API requests, 20 at a time", f"{tally(codes)}   {time.time() - start:.1f} s")
    time.sleep(6)

    first, second = (Client(SITE, agent=BROWSER).signup("scrape") for _ in range(2))
    found = copy(first, range(1, 6))[0] | copy(second, range(6, 11))[0]
    report("4. Same bot with two accounts", f"{len(found):>3} of {TOTAL} templates")
    report("5. Hidden trap address", f"status {user.call('/internal/export')[0]}")


try:
    for on in (False, True):
        controls(on)
        print(f"\nControls {'ON' if on else 'OFF'}  ({time.strftime('%H:%M:%S')})", flush=True)
        scenarios()
finally:
    controls(True)
