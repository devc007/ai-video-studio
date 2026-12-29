"""Prometheus metrics. Port 9100 is on the private network only, not behind the proxy."""
import logging
from datetime import datetime, timezone

from prometheus_client import start_http_server
from prometheus_client.core import REGISTRY, CounterMetricFamily, GaugeMetricFamily

from . import jobs, log

PORT = 9100


class StudioCollector:
    """Reads the job numbers from Postgres and Redis at each scrape.

    The worker runs each job in a child process, so counters in its memory would be lost.
    Rows are never deleted, so the counts only increase, as a counter must.
    """

    def describe(self):
        return []

    def collect(self):
        up = GaugeMetricFamily("studio_dependency_up", "1 if the service answers", labels=["name"])
        try:
            yield from self._postgres()
            up.add_metric(["postgres"], 1)
        except Exception:
            log.event("metrics_error", logging.ERROR, exc_info=True, dependency="postgres")
            up.add_metric(["postgres"], 0)
        try:
            yield from self._redis()
            up.add_metric(["redis"], 1)
        except Exception:
            log.event("metrics_error", logging.ERROR, exc_info=True, dependency="redis")
            up.add_metric(["redis"], 0)
        yield up

    def _postgres(self):
        data = jobs.metrics()
        active = GaugeMetricFamily("studio_jobs_active", "Jobs that are not finished", labels=["status"])
        finished = CounterMetricFamily("studio_jobs_finished", "Finished jobs", labels=["status"])
        for status in ("queued", "running"):
            active.add_metric([status], data["jobs"].get(status, 0))
        for status in ("succeeded", "failed"):
            finished.add_metric([status], data["jobs"].get(status, 0))
        cost = CounterMetricFamily("studio_provider_cost_paise", "Simulated provider cost", labels=["result"])
        cost.add_metric(["delivered"], data["delivered"])
        cost.add_metric(["wasted"], data["wasted"])
        yield active
        yield finished
        yield cost
        yield CounterMetricFamily("studio_job_recoveries", "Jobs recovered after a crash",
                                  value=data["recoveries"])
        yield GaugeMetricFamily("studio_queue_oldest_wait_seconds", "Wait time of the oldest queued job",
                                value=data["oldest_wait"])

    def _redis(self):
        from rq import Worker
        from rq.serializers import JSONSerializer
        from . import queueing
        now = datetime.now(timezone.utc)
        alive = 0
        for worker in Worker.all(connection=queueing.redis(), serializer=JSONSerializer):
            last = worker.last_heartbeat
            if last is not None:
                last = last if last.tzinfo else last.replace(tzinfo=timezone.utc)
                alive += (now - last).total_seconds() < 75
        yield GaugeMetricFamily("studio_workers_alive", "Workers with a recent heartbeat", value=alive)
        yield GaugeMetricFamily("studio_redis_queue_messages", "Messages in the Redis queue",
                                value=len(queueing.queue()))


def serve(collect_jobs: bool = False) -> None:
    if collect_jobs:
        REGISTRY.register(StudioCollector())
    start_http_server(PORT)
