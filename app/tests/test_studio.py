"""Tests use a real Postgres and Redis. Only the video provider is simulated."""
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from fastapi.testclient import TestClient

from studio import config, jobs, provider, queueing, reconciler, worker
from studio.db import tx
from studio.main import app


@pytest.fixture(scope="session")
def server():
    with TestClient(app) as client:
        yield client


@pytest.fixture(autouse=True)
def clean_queue_and_check_credits(server):
    queueing.redis().flushdb()
    yield
    assert jobs.credit_mismatches() == [], "A balance does not agree with the ledger"


@pytest.fixture
def new_user(server):
    def make():
        client = TestClient(app)
        body = {"email": f"{uuid.uuid4().hex}@example.test", "password": "fictional-password"}
        assert client.post("/api/signup", json=body).status_code == 201
        return client
    return make


@pytest.fixture
def user(new_user):
    return new_user()


def generate(client, prompt="a fictional red bicycle", key=None):
    return client.post("/api/generate", json={"prompt": prompt},
                       headers={"Idempotency-Key": key or uuid.uuid4().hex})


def credits(client):
    me = client.get("/api/me").json()
    return me["available"], me["reserved"]


def status(client, job_id):
    return client.get(f"/api/jobs/{job_id}").json()


def ledger(job_id):
    with tx() as conn:
        return [row["entry_type"] for row in conn.execute(
            "SELECT entry_type FROM credit_ledger WHERE job_id = %s ORDER BY id", (job_id,))]


def attempts(job_id):
    with tx() as conn:
        return conn.execute("SELECT * FROM generation_attempts WHERE job_id = %s ORDER BY attempt_no",
                            (job_id,)).fetchall()


def queue_messages(job_id):
    return sum(message.startswith(job_id) for message in queueing.queue().job_ids)


def make_stale(job_id):
    with tx() as conn:
        conn.execute("UPDATE jobs SET heartbeat_at = now() - interval '10 minutes' WHERE id = %s",
                     (job_id,))


# --- Queue and status ---

def test_generate_returns_a_job_id_immediately(user):
    start = time.perf_counter()
    response = generate(user)
    assert time.perf_counter() - start < 1
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    assert status(user, job_id)["status"] == "queued"
    assert job_id in queueing.queued_job_ids()
    assert credits(user) == (2, 1)


def test_success_charges_one_credit(user):
    job_id = generate(user).json()["job_id"]
    assert worker.run_generation(job_id) == "succeeded"
    assert status(user, job_id)["status"] == "succeeded"
    assert credits(user) == (2, 0)
    assert ledger(job_id) == ["reserve", "charge"]


def test_duplicate_queue_message_does_not_charge_again(user):
    job_id = generate(user).json()["job_id"]
    worker.run_generation(job_id)
    assert worker.run_generation(job_id) == "skipped"
    assert credits(user) == (2, 0)
    assert len(attempts(job_id)) == 1


# --- Idempotency and concurrency ---

def test_same_key_returns_the_same_job(user):
    first, second = generate(user, key="same-key-1"), generate(user, key="same-key-1")
    assert first.json()["job_id"] == second.json()["job_id"]
    assert second.json()["created"] is False
    assert credits(user) == (2, 1)


def test_same_key_with_a_different_prompt_is_rejected(user):
    generate(user, key="same-key-2")
    assert generate(user, prompt="something else", key="same-key-2").status_code == 409


def test_ten_parallel_clicks_with_one_key_make_one_job(user):
    with ThreadPoolExecutor(10) as pool:
        replies = list(pool.map(lambda _: generate(user, key="parallel-key"), range(10)))
    assert {reply.status_code for reply in replies} == {202}
    assert len({reply.json()["job_id"] for reply in replies}) == 1
    assert credits(user) == (2, 1)


def test_parallel_jobs_cannot_spend_more_than_the_balance(user):
    with ThreadPoolExecutor(10) as pool:
        codes = sorted(reply.status_code for reply in pool.map(lambda _: generate(user), range(10)))
    assert codes == [202] * 3 + [402] * 7
    assert credits(user) == (0, 3)


# --- Failures and retries ---

def test_retry_after_a_temporary_error_charges_once(user):
    job_id = generate(user, "[flaky] fictional shoes").json()["job_id"]
    assert worker.run_generation(job_id) == "retry"
    assert credits(user) == (2, 1)
    assert worker.run_generation(job_id) == "succeeded"
    assert credits(user) == (2, 0)
    assert ledger(job_id) == ["reserve", "charge"]
    assert [a["status"] for a in attempts(job_id)] == ["failed", "succeeded"]


def test_three_failed_attempts_release_the_credit(user):
    job_id = generate(user, "[fail] fictional shoes").json()["job_id"]
    assert [worker.run_generation(job_id) for _ in range(3)] == ["retry", "retry", "failed"]
    assert status(user, job_id)["status"] == "failed"
    assert credits(user) == (3, 0)
    assert ledger(job_id) == ["reserve", "release"]


def test_permanent_error_has_no_retry(user):
    job_id = generate(user, "[invalid] fictional shoes").json()["job_id"]
    assert worker.run_generation(job_id) == "failed"
    assert len(attempts(job_id)) == 1
    assert credits(user) == (3, 0)


# --- Crash recovery ---

def test_crash_continues_the_same_provider_job(user):
    """The company does not pay for a second generation."""
    job_id = generate(user).json()["job_id"]
    job = jobs.claim(job_id)
    attempt = jobs.open_attempt(job, provider.NAME)
    paid_id = provider.submit(job["prompt"], 1)
    jobs.save_provider_job_id(attempt["id"], paid_id)
    queueing.redis().flushdb()
    make_stale(job_id)  # the worker died here

    assert reconciler.run_once()["recovered"] == 1
    assert queue_messages(job_id) == 1
    assert worker.run_generation(job_id) == "succeeded"
    rows = attempts(job_id)
    assert [row["provider_job_id"] for row in rows] == [paid_id]
    assert rows[0]["provider_cost_paise"] == config.SIM_COST_PAISE
    assert credits(user) == (2, 0)


def test_old_worker_cannot_finish_a_job_it_lost(user):
    job_id = generate(user).json()["job_id"]
    old = jobs.claim(job_id)
    attempt = jobs.open_attempt(old, provider.NAME)
    make_stale(job_id)
    reconciler.run_once()
    new = jobs.claim(job_id)
    assert jobs.heartbeat(old) is False
    assert jobs.succeed(old, attempt, "simulated://old", 1) is False
    assert jobs.succeed(new, attempt, "simulated://new", 1) is True
    assert ledger(job_id) == ["reserve", "charge"]


def test_job_that_always_crashes_fails_and_releases_the_credit(user):
    job_id = generate(user).json()["job_id"]
    for _ in range(config.MAX_RECOVERIES + 1):
        job = jobs.claim(job_id)
        attempt = jobs.open_attempt(job, provider.NAME)
        jobs.save_provider_job_id(attempt["id"], "sim_0_0_ok_00000000")
        make_stale(job_id)
        reconciler.run_once()
    assert status(user, job_id)["status"] == "failed"
    assert credits(user) == (3, 0)
    assert attempts(job_id)[0]["status"] == "abandoned"
    assert attempts(job_id)[0]["provider_cost_paise"] == config.SIM_COST_PAISE


def test_job_survives_when_redis_loses_the_queue(user):
    job_id = generate(user).json()["job_id"]
    queueing.redis().flushdb()
    assert queue_messages(job_id) == 0
    reconciler.run_once()
    assert queue_messages(job_id) == 1
    reconciler.run_once()
    assert queue_messages(job_id) == 1, "The job is already in the queue"


def test_job_is_saved_when_redis_is_down(user, monkeypatch):
    def broken(_):
        raise ConnectionError("Redis is down")
    monkeypatch.setattr(queueing, "enqueue", broken)
    response = generate(user)
    monkeypatch.undo()
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    assert queue_messages(job_id) == 0
    reconciler.run_once()
    assert queue_messages(job_id) == 1


# --- Access ---

def test_login_is_required(server):
    anonymous = TestClient(app)
    assert generate(anonymous).status_code == 401
    assert anonymous.get(f"/api/jobs/{uuid.uuid4()}").status_code == 401


def test_a_user_cannot_read_the_job_of_another_user(new_user):
    owner, other = new_user(), new_user()
    job_id = generate(owner).json()["job_id"]
    assert owner.get(f"/api/jobs/{job_id}").status_code == 200
    assert other.get(f"/api/jobs/{job_id}").status_code == 404
    assert other.get("/api/jobs").json() == []


# --- Database rules ---

def test_database_blocks_a_second_settlement(user):
    job_id = generate(user).json()["job_id"]
    worker.run_generation(job_id)
    with psycopg.connect(os.environ["OWNER_DATABASE_URL"]) as conn:
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute("""INSERT INTO credit_ledger (user_id, job_id, entry_type, amount)
                            SELECT user_id, id, 'release', 1 FROM jobs WHERE id = %s""", (job_id,))


@pytest.mark.parametrize("statement", [
    "DELETE FROM jobs",
    "UPDATE credit_ledger SET amount = 100",
    "DELETE FROM credit_ledger",
    "UPDATE users SET role = 'admin'",
    "DROP TABLE jobs",
])
def test_app_role_has_limited_access(statement):
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement)


# --- Monitoring ---

def metric(name, **labels):
    from prometheus_client import REGISTRY
    return REGISTRY.get_sample_value(name, labels) or 0


def test_request_metrics_use_the_route_pattern(user):
    labels = {"method": "GET", "route": "/api/jobs/{job_id}", "status": "404"}
    before = metric("studio_http_requests_total", **labels)
    user.get(f"/api/jobs/{uuid.uuid4()}")
    assert metric("studio_http_requests_total", **labels) == before + 1


def test_job_metrics(user):
    from studio.metrics import StudioCollector

    def read():
        return {(s.name, *s.labels.values()): s.value for m in StudioCollector().collect() for s in m.samples}
    before = read()
    for prompt in ("fictional lamp", "[invalid] fictional lamp"):
        worker.run_generation(generate(user, prompt).json()["job_id"])
    generate(user)
    after = read()
    assert after["studio_jobs_finished_total", "succeeded"] == before["studio_jobs_finished_total", "succeeded"] + 1
    assert after["studio_jobs_finished_total", "failed"] == before["studio_jobs_finished_total", "failed"] + 1
    assert after["studio_jobs_active", "queued"] == before["studio_jobs_active", "queued"] + 1
    assert after["studio_dependency_up", "postgres"] == after["studio_dependency_up", "redis"] == 1


@pytest.mark.parametrize("address, broken", [
    ("/api", []),
    ("http://localhost:8000/api", ["api_address", "generate_route"]),
])
def test_probe_finds_a_wrong_api_address(monkeypatch, address, broken):
    from studio import probe

    def fake_fetch(url, method="GET", body=None):
        if not url.startswith("http://proxy:8080"):
            raise ConnectionRefusedError("connection refused")
        path = url.removeprefix("http://proxy:8080")
        return {"/": (200, '<script src="/app.js">'), "/app.js": (200, f'const API = "{address}";'),
                "/api/healthz": (200, ""), "/api/generate": (401, "")}[path]
    monkeypatch.setattr(probe, "fetch", fake_fetch)
    assert [name for name, error in probe.run("http://proxy:8080").items() if error] == broken
