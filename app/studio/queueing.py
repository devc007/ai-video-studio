"""Redis queue. JSON is used in place of pickle, because pickle can run code when it loads."""
import uuid

from redis import Redis
from rq import Queue
from rq.serializers import JSONSerializer

from . import config

_redis: Redis | None = None


def redis() -> Redis:
    global _redis
    if _redis is None:
        _redis = Redis.from_url(config.required("REDIS_URL"), socket_connect_timeout=3)
    return _redis


def queue() -> Queue:
    return Queue(config.QUEUE_NAME, connection=redis(), serializer=JSONSerializer)


def enqueue(job_id: str) -> None:
    # A duplicate queue message is safe: only one worker can claim the job in Postgres.
    queue().enqueue(
        "studio.worker.run_generation",
        str(job_id),
        job_id=f"{job_id}-{uuid.uuid4().hex[:8]}",
        job_timeout=config.RQ_JOB_TIMEOUT,
        result_ttl=300,
        failure_ttl=86400,
    )


def queued_job_ids() -> set[str]:
    return {message_id[:36] for message_id in queue().job_ids}
