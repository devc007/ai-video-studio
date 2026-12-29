"""Job states and credit rules. Each function is one database transaction.

    queued -> running -> succeeded   (reserved credit is charged)
                      -> failed      (reserved credit is released)
                      -> queued      (retry or crash recovery, reservation stays)
"""
import uuid

from . import config
from .db import tx, user_tx


class InsufficientCredits(Exception):
    pass


class IdempotencyConflict(Exception):
    pass


class UnknownTemplate(Exception):
    pass


PUBLIC_COLUMNS = """
    id, prompt, status, cost, result_url, error, created_at, started_at, finished_at,
    (SELECT count(*) FROM generation_attempts a WHERE a.job_id = jobs.id) AS attempts
"""


def create(user_id: str, prompt: str, idempotency_key: str, request_id: str,
           template_id: str | None = None) -> tuple[dict, bool]:
    """Reserve credits and create the job together. Returns (job, created)."""
    with user_tx(user_id) as conn:
        # This row lock makes requests from the same user wait for each other.
        account = conn.execute(
            "SELECT available FROM credit_accounts WHERE user_id = %s FOR UPDATE", (user_id,)
        ).fetchone()
        existing = conn.execute(
            f"SELECT {PUBLIC_COLUMNS} FROM jobs WHERE user_id = %s AND idempotency_key = %s",
            (user_id, idempotency_key),
        ).fetchone()
        if existing:
            if existing["prompt"] != prompt:
                raise IdempotencyConflict
            return existing, False
        if account is None or account["available"] < config.JOB_COST:
            raise InsufficientCredits
        if template_id and not conn.execute("SELECT id FROM templates WHERE id = %s",
                                            (template_id,)).fetchone():
            raise UnknownTemplate
        job = conn.execute(
            f"""INSERT INTO jobs (user_id, prompt, cost, idempotency_key, request_id, template_id)
                VALUES (%s, %s, %s, %s, %s, %s) RETURNING {PUBLIC_COLUMNS}""",
            (user_id, prompt, config.JOB_COST, idempotency_key, request_id, template_id),
        ).fetchone()
        conn.execute(
            """UPDATE credit_accounts SET available = available - %(c)s, reserved = reserved + %(c)s
               WHERE user_id = %(u)s""",
            {"c": config.JOB_COST, "u": user_id},
        )
        _ledger(conn, user_id, job["id"], "reserve", config.JOB_COST)
        return job, True


def get_for_user(job_id: str, user_id: str) -> dict | None:
    # Two controls: this query checks the owner, and Row Level Security checks it again.
    with user_tx(user_id) as conn:
        return conn.execute(
            f"SELECT {PUBLIC_COLUMNS} FROM jobs WHERE id = %s AND user_id = %s", (job_id, user_id)
        ).fetchone()


def list_for_user(user_id: str, limit: int = 20) -> list[dict]:
    with user_tx(user_id) as conn:
        return conn.execute(
            f"SELECT {PUBLIC_COLUMNS} FROM jobs WHERE user_id = %s ORDER BY created_at DESC LIMIT %s",
            (user_id, limit),
        ).fetchall()


def claim(job_id: str) -> dict | None:
    """Only one worker can change the job from queued to running."""
    with tx() as conn:
        return conn.execute(
            """UPDATE jobs SET status = 'running', lease_token = %s, heartbeat_at = now(),
                      started_at = coalesce(started_at, now())
               WHERE id = %s AND status = 'queued' AND next_run_at <= now()
               RETURNING id, user_id, prompt, cost, request_id, lease_token, recoveries, template_id""",
            (uuid.uuid4(), job_id),
        ).fetchone()


def internal_prompt(template_id: str | None) -> str:
    """Only the worker login can read this column. Do not log it or send it to a user."""
    if template_id is None:
        return ""
    with tx() as conn:
        return conn.execute("SELECT internal_prompt FROM templates WHERE id = %s",
                            (template_id,)).fetchone()["internal_prompt"]


def heartbeat(job: dict) -> bool:
    """Returns False if this worker does not own the job now."""
    with tx() as conn:
        return conn.execute(
            """UPDATE jobs SET heartbeat_at = now()
               WHERE id = %s AND status = 'running' AND lease_token = %s""",
            (job["id"], job["lease_token"]),
        ).rowcount == 1


def open_attempt(job: dict, provider: str) -> dict:
    """Continue the attempt that a crash interrupted, or start a new one."""
    with tx() as conn:
        attempt = conn.execute(
            "SELECT * FROM generation_attempts WHERE job_id = %s AND status = 'running'", (job["id"],)
        ).fetchone()
        if attempt:
            return attempt
        return conn.execute(
            """INSERT INTO generation_attempts (job_id, attempt_no, provider)
               SELECT %(j)s, coalesce(max(attempt_no), 0) + 1, %(p)s
               FROM generation_attempts WHERE job_id = %(j)s
               RETURNING *""",
            {"j": job["id"], "p": provider},
        ).fetchone()


def save_provider_job_id(attempt_id: str, provider_job_id: str) -> None:
    with tx() as conn:
        conn.execute(
            "UPDATE generation_attempts SET provider_job_id = %s WHERE id = %s",
            (provider_job_id, attempt_id),
        )


def succeed(job: dict, attempt: dict, url: str, cost_paise: int) -> bool:
    with tx() as conn:
        if not _finish(conn, job, "succeeded", url=url):
            return False
        _close_attempt(conn, attempt["id"], "succeeded", cost_paise)
        conn.execute(
            "UPDATE credit_accounts SET reserved = reserved - %s WHERE user_id = %s",
            (job["cost"], job["user_id"]),
        )
        _ledger(conn, job["user_id"], job["id"], "charge", job["cost"])
        return True


def fail_attempt(job: dict, attempt: dict, error: str, retryable: bool, cost_paise: int) -> str:
    """Returns 'retry', 'failed', or 'lost' (another worker owns the job)."""
    with tx() as conn:
        if retryable and attempt["attempt_no"] < config.MAX_ATTEMPTS:
            delay = config.RETRY_DELAY_SECONDS * 2 ** (attempt["attempt_no"] - 1)
            changed = conn.execute(
                """UPDATE jobs SET status = 'queued', lease_token = NULL, heartbeat_at = NULL,
                          next_run_at = now() + make_interval(secs => %s)
                   WHERE id = %s AND status = 'running' AND lease_token = %s""",
                (delay, job["id"], job["lease_token"]),
            ).rowcount
            if not changed:
                return "lost"
            _close_attempt(conn, attempt["id"], "failed", cost_paise, error)
            return "retry"
        if not _finish(conn, job, "failed", error=error):
            return "lost"
        _close_attempt(conn, attempt["id"], "failed", cost_paise, error)
        _release(conn, job)
        return "failed"


# --- Used by the reconciler ---

def requeue_abandoned() -> list[dict]:
    """The worker stopped sending heartbeats. Give the job back to the queue."""
    with tx() as conn:
        return conn.execute(
            """UPDATE jobs SET status = 'queued', lease_token = NULL, heartbeat_at = NULL,
                      recoveries = recoveries + 1, next_run_at = now()
               WHERE status = 'running' AND recoveries < %s
                 AND heartbeat_at < now() - make_interval(secs => %s)
               RETURNING id, request_id, recoveries""",
            (config.MAX_RECOVERIES, config.STALE_SECONDS),
        ).fetchall()


def fail_unrecoverable() -> list[dict]:
    """The job crashed too many times. Fail it and give the credit back to the user."""
    with tx() as conn:
        rows = conn.execute(
            """UPDATE jobs SET status = 'failed', lease_token = NULL, finished_at = now(),
                      error = 'The job stopped too many times'
               WHERE status = 'running' AND recoveries >= %s
                 AND heartbeat_at < now() - make_interval(secs => %s)
               RETURNING id, user_id, cost, request_id""",
            (config.MAX_RECOVERIES, config.STALE_SECONDS),
        ).fetchall()
        for job in rows:
            # We do not know the provider's result, so we record the full cost as lost.
            conn.execute(
                """UPDATE generation_attempts
                   SET status = 'abandoned', finished_at = now(), error = 'Worker lost',
                       provider_cost_paise = CASE WHEN provider_job_id IS NULL THEN 0 ELSE %s END
                   WHERE job_id = %s AND status = 'running'""",
                (config.SIM_COST_PAISE, job["id"]),
            )
            _release(conn, job)
        return rows


def due_jobs() -> list[dict]:
    """Queued jobs that must be in Redis now: retries, and jobs that Redis lost."""
    with tx() as conn:
        return conn.execute(
            """SELECT id, request_id FROM jobs
               WHERE status = 'queued' AND next_run_at <= now()
                 AND created_at < now() - make_interval(secs => %s)
               ORDER BY next_run_at LIMIT 1000""",
            (config.ENQUEUE_GRACE_SECONDS,),
        ).fetchall()


def credit_mismatches() -> list[dict]:
    """Compare each balance with the ledger. The result must always be empty."""
    with tx() as conn:
        return conn.execute(
            """SELECT * FROM (
                 SELECT a.user_id, a.available, a.reserved,
                   coalesce(sum(CASE l.entry_type WHEN 'grant' THEN amount WHEN 'release' THEN amount
                                WHEN 'reserve' THEN -amount ELSE 0 END), 0) AS expected_available,
                   coalesce(sum(CASE l.entry_type WHEN 'reserve' THEN amount WHEN 'charge' THEN -amount
                                WHEN 'release' THEN -amount ELSE 0 END), 0) AS expected_reserved
                 FROM credit_accounts a LEFT JOIN credit_ledger l USING (user_id)
                 GROUP BY a.user_id) t
               WHERE available <> expected_available OR reserved <> expected_reserved"""
        ).fetchall()


def metrics() -> dict:
    """Numbers for Prometheus."""
    with tx() as conn:
        by_status = conn.execute("SELECT status, count(*) AS n FROM jobs GROUP BY status").fetchall()
        totals = conn.execute(
            """SELECT coalesce(sum(recoveries), 0) AS recoveries,
                      coalesce(extract(epoch FROM max(now() - next_run_at)
                               FILTER (WHERE status = 'queued' AND next_run_at <= now())), 0) AS oldest_wait
               FROM jobs"""
        ).fetchone()
        # The cost is wasted if the user did not get a video from that attempt.
        cost = conn.execute(
            """SELECT coalesce(sum(provider_cost_paise) FILTER (WHERE status = 'succeeded'), 0) AS delivered,
                      coalesce(sum(provider_cost_paise) FILTER (WHERE status <> 'succeeded'), 0) AS wasted
               FROM generation_attempts"""
        ).fetchone()
    numbers = {key: float(value) for key, value in {**totals, **cost}.items()}
    return {"jobs": {row["status"]: row["n"] for row in by_status}, **numbers}


# --- Helpers: use these only inside a transaction ---

def _ledger(conn, user_id, job_id, entry_type: str, amount: int) -> None:
    conn.execute(
        "INSERT INTO credit_ledger (user_id, job_id, entry_type, amount) VALUES (%s, %s, %s, %s)",
        (user_id, job_id, entry_type, amount),
    )


def _finish(conn, job: dict, status: str, url: str | None = None, error: str | None = None) -> bool:
    return conn.execute(
        """UPDATE jobs SET status = %s, result_url = %s, error = %s, lease_token = NULL,
                  finished_at = now()
           WHERE id = %s AND status = 'running' AND lease_token = %s""",
        (status, url, error, job["id"], job["lease_token"]),
    ).rowcount == 1


def _close_attempt(conn, attempt_id, status: str, cost_paise: int, error: str | None = None) -> None:
    conn.execute(
        """UPDATE generation_attempts
           SET status = %s, provider_cost_paise = %s, error = %s, finished_at = now() WHERE id = %s""",
        (status, cost_paise, error, attempt_id),
    )


def _release(conn, job: dict) -> None:
    conn.execute(
        """UPDATE credit_accounts SET available = available + %(c)s, reserved = reserved - %(c)s
           WHERE user_id = %(u)s""",
        {"c": job["cost"], "u": job["user_id"]},
    )
    _ledger(conn, job["user_id"], job["id"], "release", job["cost"])
