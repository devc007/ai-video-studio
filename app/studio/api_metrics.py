"""Metrics of the API process. Only the API imports this file, so no other service reports them."""
from prometheus_client import Counter, Histogram

HTTP_REQUESTS = Counter("studio_http_requests", "HTTP requests", ["method", "route", "status"])
HTTP_DURATION = Histogram("studio_http_request_duration_seconds", "HTTP response time", ["route"],
                          buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10))
SIGNUPS = Counter("studio_signups", "New accounts")
LOGINS = Counter("studio_logins", "Successful logins")
GENERATE_REQUESTS = Counter("studio_generate_requests", "Generate Video requests from logged-in users")


def observe_request(method: str, route: str, status: int, seconds: float) -> None:
    HTTP_REQUESTS.labels(method, route, str(status)).inc()
    HTTP_DURATION.labels(route).observe(seconds)
