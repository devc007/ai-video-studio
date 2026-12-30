"""Tests use a real Postgres and Redis. Only the video provider is simulated."""
import hashlib
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from fastapi.testclient import TestClient

from studio import auth, config, jobs, provider, queueing, reconciler, worker
from studio.db import tx, user_tx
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


def signup_body(client):
    task = client.get("/api/challenge").json()
    n = 0
    while hashlib.sha256(f"{task['challenge']}:{n}".encode()).digest()[0] >> (8 - task["bits"]):
        n += 1
    return {"email": f"{uuid.uuid4().hex}@example.test", "password": "fictional-password",
            "challenge": task["challenge"], "answer": str(n)}


@pytest.fixture
def new_user(server):
    def make():
        client = TestClient(app)
        body = signup_body(client)
        assert client.post("/api/signup", json=body).status_code == 201
        client.email = body["email"]
        return client
    return make


def user_id(client):
    return auth.jwt.decode(client.cookies["session"], options={"verify_signature": False})["sub"]


def owner_sql(statement, *values):
    with psycopg.connect(os.environ["OWNER_DATABASE_URL"]) as conn:
        return conn.execute(statement, values)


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
    paid_id = provider.submit(job["prompt"], "", 1)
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


@pytest.mark.parametrize("login, statement", [
    ("API", "DELETE FROM jobs"),
    ("API", "UPDATE jobs SET status = 'succeeded'"),
    ("API", "UPDATE credit_ledger SET amount = 100"),
    ("API", "SELECT password_hash FROM users"),
    ("API", "SELECT internal_prompt FROM templates"),
    ("API", "SELECT * FROM audit_log"),
    ("API", "DROP TABLE jobs"),
    ("WORKER", "SELECT email FROM users"),
    ("WORKER", "DELETE FROM credit_ledger"),
    ("WORKER", "SELECT * FROM auth_find('x@example.test')"),
])
def test_database_logins_have_limited_access(login, statement):
    with psycopg.connect(os.environ[f"{login}_DATABASE_URL"]) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement)


def test_row_level_security_isolates_users(new_user):
    """Even a query without a WHERE clause gets only the rows of the current user."""
    owner, other = new_user(), new_user()
    generate(owner)
    for table in ("jobs", "credit_accounts", "credit_ledger"):
        with user_tx(user_id(owner)) as conn:
            rows = conn.execute(f"SELECT user_id FROM {table}").fetchall()
            assert rows and {str(row["user_id"]) for row in rows} == {user_id(owner)}
        with user_tx(user_id(other)) as conn:
            assert user_id(owner) not in {str(r["user_id"]) for r in conn.execute(f"SELECT user_id FROM {table}")}
    with psycopg.connect(os.environ["API_DATABASE_URL"]) as conn:
        assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0, "No user means no rows"


@pytest.mark.parametrize("statement", [
    "UPDATE credit_accounts SET available = available + 100",
    "INSERT INTO credit_ledger (user_id, entry_type, amount) VALUES (app_user_id(), 'grant', 100)",
])
def test_api_login_cannot_create_credits(user, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with user_tx(user_id(user)) as conn:
            conn.execute(statement)


# --- Security ---

def test_logout_cancels_a_copied_session(user):
    copied = user.cookies["session"]
    assert user.post("/api/logout").status_code == 204
    assert TestClient(app, cookies={"session": copied}).get("/api/me").status_code == 401


def test_signup_challenge_works_once(server):
    client = TestClient(app)
    body = signup_body(client)
    assert client.post("/api/signup", json={**body, "answer": "x"}).status_code == 403
    assert client.post("/api/signup", json=body).status_code == 201
    assert client.post("/api/signup", json={**body, "email": "second@example.test"}).status_code == 403
    forged = body["challenge"][:-1] + ("0" if body["challenge"][-1] != "0" else "1")
    assert client.post("/api/signup", json={**body, "challenge": forged}).status_code == 403


def test_password_guessing_is_stopped(user):
    login = {"email": user.email, "password": "wrong-password-1"}
    codes = [TestClient(app).post("/api/login", json=login).status_code for _ in range(12)]
    assert codes == [401] * config.LOGIN_FAILURES_MAX + [429] * 2


def test_validation_error_does_not_repeat_the_password(server):
    reply = server.post("/api/login", json={"email": "x@example.test", "password": "short-pw"})
    assert reply.status_code == 422 and "short-pw" not in reply.text


def test_templates_show_no_internal_prompt_and_have_a_limit(user):
    first = user.get("/api/templates?page=1")
    assert set(first.json()["items"][0]) == {"id", "name", "category", "description"}
    codes = [user.get(f"/api/templates?page={page}").status_code for page in range(1, 11)]
    assert codes == [200] * 6 + [429] * 4, "72 different templates in one hour"
    assert user.get("/api/templates?page=1").status_code == 200, "A page that was read before is free"


def test_job_with_a_template(user):
    template = user.get("/api/templates").json()["items"][0]["id"]
    body = {"prompt": "fictional lamp", "template_id": template}
    reply = user.post("/api/generate", json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert worker.run_generation(reply.json()["job_id"]) == "succeeded"
    assert "INTERNAL" in jobs.internal_prompt(template)
    assert "INTERNAL" not in user.get("/api/jobs").text
    missing = user.post("/api/generate", json={**body, "template_id": str(uuid.uuid4())},
                        headers={"Idempotency-Key": uuid.uuid4().hex})
    assert missing.status_code == 404


def test_only_the_owner_gets_the_video(new_user):
    owner, other = new_user(), new_user()
    job_id = generate(owner).json()["job_id"]
    assert owner.get(f"/api/jobs/{job_id}/video").status_code == 404
    worker.run_generation(job_id)
    assert "SIMULATED" in owner.get(status(owner, job_id)["result_url"]).text
    assert other.get(f"/api/jobs/{job_id}/video").status_code == 404
    assert TestClient(app).get(f"/api/jobs/{job_id}/video").status_code == 401


def test_admin_function_needs_the_admin_role_and_is_recorded(new_user):
    normal, admin = new_user(), new_user()
    assert normal.get("/api/admin/overview").status_code == 403
    owner_sql("UPDATE users SET role = 'admin' WHERE email = %s", admin.email)
    assert admin.get("/api/admin/overview").json()["users"] >= 2
    with psycopg.connect(os.environ["OWNER_DATABASE_URL"]) as conn:
        actors = [str(row[0]) for row in conn.execute("SELECT actor_id FROM audit_log")]
    assert user_id(admin) in actors and user_id(normal) not in actors


def test_worker_refuses_other_functions(server):
    allowed = queueing.queue().enqueue(worker.ALLOWED_FUNCTION, "x")
    foreign = queueing.queue().enqueue("platform.node")
    callback = queueing.queue().enqueue(worker.ALLOWED_FUNCTION, "x")
    callback._success_callback_name = "platform.node"
    assert [worker.message_allowed(m) for m in (allowed, foreign, callback)] == [True, False, False]


def test_password_checks_run_at_most_four_at_a_time(user, monkeypatch):
    running, highest = [], []

    def slow_verify(*_):
        running.append(1)
        highest.append(len(running))
        time.sleep(0.02)
        running.pop()
        raise auth.VerificationError
    monkeypatch.setattr(auth, "hasher", type("Fake", (), {"verify": staticmethod(slow_verify)}))
    with ThreadPoolExecutor(20) as pool:
        list(pool.map(lambda n: auth.login(f"{n}@example.test", "x"), range(40)))
    assert max(highest) == config.HASH_PARALLEL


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
