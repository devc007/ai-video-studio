"""Receives alerts from Alertmanager and writes them as JSON logs.

It takes the place of Slack or email in this demo, so the repository needs no real webhook.
"""
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import log


class Handler(BaseHTTPRequestHandler):
    def _reply(self, status: int) -> None:
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self._reply(200)

    def do_POST(self):
        try:
            size = min(int(self.headers.get("Content-Length", 0)), 1_000_000)
            alerts = json.loads(self.rfile.read(size))["alerts"]
            for alert in alerts:
                firing = alert["status"] == "firing"
                log.event("alert_received", logging.ERROR if firing else logging.INFO,
                          alert=alert["labels"]["alertname"], status=alert["status"],
                          severity=alert["labels"].get("severity"),
                          summary=alert["annotations"].get("summary"),
                          runbook=alert["annotations"].get("runbook"), started_at=alert["startsAt"])
            self._reply(200)
        except (ValueError, KeyError, TypeError):
            self._reply(400)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    log.setup("alert-receiver")
    log.event("alert_receiver_started")
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
