"""JSON logs: one object on each line, with request_id and job_id when they are known."""
import json
import logging
import sys
from datetime import datetime, timezone

SERVICE = "unknown"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "service": SERVICE,
            "event": record.getMessage(),
            **getattr(record, "fields", {}),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def setup(service: str) -> None:
    global SERVICE
    SERVICE = service
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    logging.getLogger("rq").setLevel(logging.WARNING)


def event(name: str, level: int = logging.INFO, /, exc_info: bool = False, **fields) -> None:
    logging.getLogger("studio").log(level, name, extra={"fields": fields}, exc_info=exc_info)
