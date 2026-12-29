"""Synthetic user: tests the live website in the same way as a browser, every 30 seconds.

It takes the API address from the live app.js. If a deployment ships a wrong address,
such as http://localhost:8000/api, the probe fails even if no user request reaches the API.
It creates no job, so it costs no credits.
"""
import logging
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin

from prometheus_client import Gauge

from . import config, log, metrics

ALIVE_FILE = Path("/tmp/alive")
SUCCESS = Gauge("studio_probe_success", "1 if this step of the user journey works", ["check"])
LAST_RUN = Gauge("studio_probe_last_run_timestamp_seconds", "Time of the last probe")


def fetch(url: str, method: str = "GET", body: bytes | None = None) -> tuple[int, str]:
    request = urllib.request.Request(url, method=method, data=body, headers={
        "Content-Type": "application/json", "User-Agent": "studio-probe"})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read(200_000).decode()
    except urllib.error.HTTPError as error:
        return error.code, ""


def run(site: str) -> dict[str, str]:
    """Returns the error text for each check. An empty text is a pass."""
    errors = {"page": "", "api_address": "", "generate_route": ""}
    api = ""
    try:
        page_status, page = fetch(site + "/")
        script_status, script = fetch(site + "/app.js")
        match = re.search(r'const API = "([^"]*)"', script)
        if page_status != 200 or script_status != 200 or "/app.js" not in page or not match:
            errors["page"] = f"page={page_status} script={script_status} address_found={bool(match)}"
        else:
            api = urljoin(site, match.group(1))
    except OSError as error:
        errors["page"] = str(error)

    # Each step needs the step before it.
    steps = (("api_address", "/healthz", "GET", None, 200),
             # 401 proves that the route exists and that it needs a login.
             ("generate_route", "/generate", "POST", b"{}", 401))
    for name, path, method, body, expected in steps:
        if not api:
            errors[name] = "no API address"
            continue
        try:
            status, _ = fetch(api + path, method, body)
            if status != expected:
                errors[name] = f"{api}{path} returned {status}, expected {expected}"
        except OSError as error:
            errors[name] = f"{api}{path}: {error}"
    return errors


def main() -> None:
    log.setup("probe")
    metrics.serve()
    site = config.required("PROBE_URL")
    interval = config.integer("PROBE_SECONDS", 30)
    log.event("probe_started", site=site, interval=interval)
    while True:
        errors = run(site)
        for name, error in errors.items():
            SUCCESS.labels(name).set(0 if error else 1)
        if any(errors.values()):
            log.event("probe_failed", logging.ERROR, **{k: v for k, v in errors.items() if v})
        LAST_RUN.set(time.time())
        ALIVE_FILE.touch()
        time.sleep(interval)


if __name__ == "__main__":
    main()
