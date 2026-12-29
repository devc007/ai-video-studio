"""Repairs jobs that a crash, a lost queue message, or a temporary error stopped."""
import logging
import time
from pathlib import Path

from prometheus_client import Gauge

from . import config, jobs, log, metrics, queueing

ALIVE_FILE = Path("/tmp/alive")
CREDIT_MISMATCHES = Gauge("studio_credit_mismatches", "Accounts that do not agree with the ledger")


def run_once() -> dict:
    failed = jobs.fail_unrecoverable()
    for job in failed:
        log.event("job_failed", logging.ERROR, job_id=job["id"], request_id=job["request_id"],
                  error="too many recoveries", credits_released=job["cost"])

    recovered = jobs.requeue_abandoned()
    for job in recovered:
        log.event("job_recovered", logging.WARNING, job_id=job["id"],
                  request_id=job["request_id"], recoveries=job["recoveries"])

    due = jobs.due_jobs()
    in_redis = queueing.queued_job_ids() if due else set()
    enqueued = [job for job in due if str(job["id"]) not in in_redis]
    for job in enqueued:
        queueing.enqueue(job["id"])
        log.event("job_enqueued", job_id=job["id"], request_id=job["request_id"], source="reconciler")

    mismatches = jobs.credit_mismatches()
    for row in mismatches:
        log.event("credit_mismatch", logging.ERROR, **row)
    CREDIT_MISMATCHES.set(len(mismatches))
    return {"failed": len(failed), "recovered": len(recovered),
            "enqueued": len(enqueued), "mismatches": len(mismatches)}


def main() -> None:
    log.setup("reconciler")
    metrics.serve(collect_jobs=True)
    log.event("reconciler_started", version=config.APP_VERSION)
    while True:
        try:
            run_once()
            ALIVE_FILE.touch()
        except Exception:
            log.event("reconcile_error", logging.ERROR, exc_info=True)
        time.sleep(config.RECONCILE_SECONDS)


if __name__ == "__main__":
    main()
