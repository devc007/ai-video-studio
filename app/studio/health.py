"""Container health checks: python -m studio.health api|worker|reconciler|probe"""
import sys
import time
import urllib.request
from datetime import datetime, timezone

from . import config


def api() -> bool:
    with urllib.request.urlopen("http://127.0.0.1:8000/api/readyz", timeout=3) as response:
        return response.status == 200


def worker() -> bool:
    from rq import Worker
    from rq.serializers import JSONSerializer
    from . import queueing
    from .worker import NAME_FILE
    found = Worker.find_by_key(f"rq:worker:{NAME_FILE.read_text()}",
                               connection=queueing.redis(), serializer=JSONSerializer)
    if found is None or found.last_heartbeat is None:
        return False
    last = found.last_heartbeat
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - last).total_seconds() < 90


def reconciler() -> bool:
    from .reconciler import ALIVE_FILE
    return time.time() - ALIVE_FILE.stat().st_mtime < config.RECONCILE_SECONDS * 3 + 15


def probe() -> bool:
    from .probe import ALIVE_FILE
    return time.time() - ALIVE_FILE.stat().st_mtime < config.integer("PROBE_SECONDS", 30) * 3


if __name__ == "__main__":
    try:
        healthy = {"api": api, "worker": worker, "reconciler": reconciler, "probe": probe}[sys.argv[1]]()
    except Exception as error:
        print(error)
        healthy = False
    sys.exit(0 if healthy else 1)
