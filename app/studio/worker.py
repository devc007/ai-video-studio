import logging
import socket
import time
import uuid
from pathlib import Path

from rq import Worker as RqWorker
from rq.serializers import JSONSerializer

from . import config, jobs, log, provider, queueing

NAME_FILE = Path("/tmp/worker-name")
ALLOWED_FUNCTION = "studio.worker.run_generation"


def message_allowed(message) -> bool:
    """A queue message contains a function name. Accept only our own function and no callbacks."""
    try:
        callbacks = (message._success_callback_name, message._failure_callback_name,
                     message._stopped_callback_name)
        return message.func_name == ALLOWED_FUNCTION and not any(callbacks)
    except Exception:
        return False


class Worker(RqWorker):
    def execute_job(self, job, queue):
        if message_allowed(job):
            return super().execute_job(job, queue)
        log.event("queue_message_refused", logging.ERROR, message_id=job.id)
        queue.connection.lrem(queue.intermediate_queue_key, 1, job.id)
        self.handle_job_failure(job, queue, exc_string="This function is not allowed")


def run_generation(job_id: str) -> str:
    """Run one job. If this process stops at any point, the reconciler recovers the job."""
    job = jobs.claim(job_id)
    if job is None:
        log.event("job_skipped", job_id=job_id, reason="already claimed, finished, or not due")
        return "skipped"

    attempt = jobs.open_attempt(job, provider.NAME)
    ids = {"job_id": job_id, "request_id": job["request_id"], "attempt": attempt["attempt_no"]}
    provider_job_id = attempt["provider_job_id"]
    if provider_job_id:
        log.event("job_resumed", provider_job_id=provider_job_id, **ids)
    else:
        # Limitation: a crash between these two lines can cause one more provider call.
        # A real provider must get attempt["id"] as its idempotency key to prevent this.
        provider_job_id = provider.submit(
            job["prompt"], jobs.internal_prompt(job["template_id"]), attempt["attempt_no"])
        jobs.save_provider_job_id(attempt["id"], provider_job_id)
        log.event("job_started", provider_job_id=provider_job_id, **ids)

    while not (result := provider.poll(provider_job_id)).done:
        if not jobs.heartbeat(job):
            log.event("job_lease_lost", logging.WARNING, **ids)
            return "lost"
        time.sleep(config.HEARTBEAT_SECONDS)

    if result.ok:
        # Save the file first, so a job is never "succeeded" without its video.
        Path(config.VIDEO_DIR, f"{job['id']}.txt").write_text("SIMULATED VIDEO. This is not a real video file.\n")
        url = f"/api/jobs/{job['id']}/video"
        outcome = "succeeded" if jobs.succeed(job, attempt, url, result.cost_paise) else "lost"
    else:
        outcome = jobs.fail_attempt(job, attempt, result.error, result.retryable, result.cost_paise)
    level = logging.INFO if outcome == "succeeded" else logging.WARNING
    log.event(f"job_{outcome}", level, error=result.error,
              provider_cost_paise=result.cost_paise, **ids)
    return outcome


def main() -> None:
    log.setup("worker")
    # The name is unique, so a restarted container does not conflict with its old registration.
    name = f"{socket.gethostname()}-{uuid.uuid4().hex[:6]}"
    NAME_FILE.write_text(name)
    log.event("worker_started", worker=name, version=config.APP_VERSION)
    Worker(
        [queueing.queue()], name=name, connection=queueing.redis(),
        serializer=JSONSerializer, worker_ttl=60, job_monitoring_interval=15,
    ).work(logging_level="WARNING")


if __name__ == "__main__":
    main()
