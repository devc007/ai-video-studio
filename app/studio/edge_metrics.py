"""Counts the requests at the edge, from the Nginx log, for Prometheus.

It shares the network of the proxy container. Nginx sends each log line to 127.0.0.1:5140 (UDP),
so a stopped counter can never stop or slow the website.

After a restart of the proxy, this container is still in the old network and receives nothing.
The probe visits the site every 30 seconds, so a silent minute means this. Then it stops, and
Docker starts it again in the new network.
"""
import json
import logging
import socket
import sys
from pathlib import Path

from prometheus_client import Counter

from . import log, metrics

ALIVE_FILE = Path("/tmp/alive")
SILENT_SECONDS = 60
REASONS = ("rate_limit", "bad_agent", "bad_request", "hidden_path", "honeypot")
REQUESTS = Counter("studio_edge_requests", "Requests at the edge", ["status"])
BLOCKED = Counter("studio_edge_blocked", "Requests that the edge stopped", ["reason"])


def count(line: str) -> None:
    entry = json.loads(line[line.index("{"):])
    REQUESTS.labels(str(entry["status"])).inc()
    reason = "rate_limit" if entry.get("limit") == "REJECTED" else entry.get("blocked")
    if reason in REASONS:
        BLOCKED.labels(reason).inc()


def main() -> None:
    log.setup("edge-metrics")
    for reason in REASONS:
        BLOCKED.labels(reason)  # start each counter at 0
    metrics.serve()
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 5140))
    server.settimeout(SILENT_SECONDS)
    log.event("edge_metrics_started")
    ALIVE_FILE.touch()
    while True:
        try:
            count(server.recv(8192).decode(errors="replace"))
        except TimeoutError:
            log.event("edge_log_silent", logging.ERROR)
            sys.exit(1)
        except (ValueError, KeyError):
            log.event("edge_log_unreadable", logging.WARNING)


if __name__ == "__main__":
    main()
