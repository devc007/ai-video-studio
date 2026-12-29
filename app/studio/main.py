import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from psycopg.errors import InsufficientPrivilege
from pydantic import BaseModel, Field

from . import api_metrics, auth, config, db, jobs, log, metrics, protect, queueing


@asynccontextmanager
async def lifespan(_: FastAPI):
    auth._secret()  # stop at startup if the secret is missing or weak
    db.pool("API_DATABASE_URL")
    log.event("api_started", version=config.APP_VERSION)
    yield
    db.close()


# The API documentation pages are off, because they show every route to the public.
app = FastAPI(title="AI Video Studio", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)

User = Annotated[dict, Depends(auth.current_user)]


@app.middleware("http")
async def request_log(request: Request, call_next):
    incoming = request.headers.get("x-request-id", "")
    request_id = incoming if re.fullmatch(r"[A-Za-z0-9-]{8,64}", incoming) else uuid.uuid4().hex
    request.state.request_id = request_id
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        log.event("unhandled_error", logging.ERROR, exc_info=True, request_id=request_id)
        response = JSONResponse({"detail": "Internal error", "request_id": request_id}, 500)
    response.headers["X-Request-ID"] = request_id
    response.headers["Cache-Control"] = "no-store"
    if request.url.path not in ("/api/healthz", "/api/readyz"):
        # The route pattern, not the path: one label for all job IDs
        route = getattr(request.scope.get("route"), "path", "unmatched")
        api_metrics.observe_request(request.method, route, response.status_code,
                                time.perf_counter() - start)
        log.event("http_request", request_id=request_id, method=request.method,
                  path=request.url.path, status=response.status_code,
                  duration_ms=round((time.perf_counter() - start) * 1000, 1),
                  user_id=getattr(request.state, "user_id", None))
    return response


@app.exception_handler(RequestValidationError)
async def invalid_input(_: Request, error: RequestValidationError):
    # The standard reply repeats the input, which can be a password.
    fields = [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in error.errors()]
    return JSONResponse({"detail": fields}, 422)


class Credentials(BaseModel):
    email: str = Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=10, max_length=128)


class Signup(Credentials):
    challenge: str = Field(max_length=200, pattern=r"^\d{10}\.[0-9a-f]{24}\.[0-9a-f]{64}$")
    answer: str = Field(max_length=20)


class GenerateRequest(BaseModel):
    prompt: str = Field(min_length=3, max_length=500)
    template_id: uuid.UUID | None = None


def _start_session(response: Response, user: dict) -> dict:
    response.set_cookie(auth.COOKIE, auth.token(user), max_age=config.SESSION_HOURS * 3600,
                        httponly=True, samesite="strict", secure=config.COOKIE_SECURE, path="/api")
    return {"email": user["email"]}


@app.get("/api/challenge")
def challenge():
    return {"challenge": protect.new_challenge(), "bits": config.SIGNUP_POW_BITS}


@app.post("/api/signup", status_code=201)
def signup(body: Signup, response: Response):
    if not protect.challenge_ok(body.challenge, body.answer):
        raise HTTPException(403, "The bot check failed. Try again")
    user = auth.signup(body.email, body.password)
    if user is None:
        raise HTTPException(409, "This email is already in use")
    api_metrics.SIGNUPS.inc()
    return _start_session(response, user)


@app.post("/api/login")
def login(body: Credentials, response: Response):
    if protect.login_blocked(body.email):
        api_metrics.LOGIN_FAILURES.inc()
        raise HTTPException(429, "Too many wrong passwords. Try again in 15 minutes")
    user = auth.login(body.email, body.password)
    protect.login_result(body.email, user is not None)
    if user is None:
        api_metrics.LOGIN_FAILURES.inc()
        raise HTTPException(401, "Wrong email or password")
    api_metrics.LOGINS.inc()
    return _start_session(response, user)


@app.post("/api/logout", status_code=204)
def logout(response: Response, user: User):
    auth.logout(user["id"])
    response.delete_cookie(auth.COOKIE, path="/api")


@app.get("/api/me")
def me(user: User):
    return {"email": user["email"], "available": user["available"], "reserved": user["reserved"]}


@app.post("/api/generate", status_code=202)
def generate(body: GenerateRequest, request: Request, user: User,
             idempotency_key: Annotated[str, Header(min_length=8, max_length=100)]):
    api_metrics.GENERATE_REQUESTS.inc()
    request_id = request.state.request_id
    try:
        job, created = jobs.create(user["id"], body.prompt, idempotency_key, request_id,
                                   body.template_id)
    except jobs.InsufficientCredits:
        raise HTTPException(402, "Not enough credits") from None
    except jobs.UnknownTemplate:
        raise HTTPException(404, "Template not found") from None
    except jobs.IdempotencyConflict:
        raise HTTPException(409, "This Idempotency-Key was used with a different prompt") from None
    if created:
        log.event("job_created", job_id=job["id"], request_id=request_id, user_id=user["id"])
        try:
            queueing.enqueue(job["id"])
        except Exception:
            # The job is safe in Postgres. The reconciler adds it to Redis later.
            log.event("enqueue_failed", logging.ERROR, exc_info=True,
                      job_id=job["id"], request_id=request_id)
    return {"job_id": job["id"], "status": job["status"], "created": created}


@app.get("/api/jobs")
def list_jobs(user: User):
    return jobs.list_for_user(user["id"])


def _own_job(job_id: uuid.UUID, user: dict) -> dict:
    job = jobs.get_for_user(job_id, user["id"])
    if job is None:
        api_metrics.ACCESS_DENIED.labels("job").inc()
        log.event("access_denied", logging.WARNING, kind="job", job_id=job_id, user_id=user["id"])
        # The same answer for "does not exist" and "belongs to another user"
        raise HTTPException(404, "Job not found")
    return job


@app.get("/api/jobs/{job_id}")
def get_job(job_id: uuid.UUID, user: User):
    return _own_job(job_id, user)


@app.get("/api/jobs/{job_id}/video")
def get_video(job_id: uuid.UUID, user: User):
    job = _own_job(job_id, user)
    path = Path(config.VIDEO_DIR, f"{job['id']}.txt")
    if job["status"] != "succeeded" or not path.is_file():
        raise HTTPException(404, "The video is not ready")
    return FileResponse(path, media_type="text/plain", filename=f"simulated-video-{job['id']}.txt")


@app.get("/api/templates")
def list_templates(user: User, page: Annotated[int, Query(ge=1, le=1000)] = 1):
    """Public template data only. The API login cannot read internal_prompt."""
    size = 12
    with db.api_tx() as conn:
        total = conn.execute("SELECT count(id) AS n FROM templates").fetchone()["n"]
        items = conn.execute(
            """SELECT id, name, category, description FROM templates
               ORDER BY position LIMIT %s OFFSET %s""", (size, (page - 1) * size)).fetchall()
    if not protect.templates_allowed(user["id"], [str(item["id"]) for item in items]):
        api_metrics.EXTRACTION_BLOCKED.inc()
        log.event("extraction_blocked", logging.WARNING, user_id=user["id"], page=page)
        raise HTTPException(429, "You have opened many templates. Try again later")
    return {"items": items, "page": page, "pages": -(-total // size)}


@app.get("/api/admin/overview")
def admin_overview(user: User):
    try:
        with db.api_tx() as conn:
            result = conn.execute("SELECT admin_overview(%s) AS data", (user["id"],)).fetchone()["data"]
    except InsufficientPrivilege:
        api_metrics.ACCESS_DENIED.labels("admin").inc()
        log.event("access_denied", logging.WARNING, kind="admin", user_id=user["id"])
        raise HTTPException(403, "Admin role is necessary") from None
    api_metrics.ADMIN_REQUESTS.inc()
    log.event("admin_request", logging.WARNING, action="overview", user_id=user["id"])
    return result


@app.get("/api/healthz")
def healthz():
    return {"status": "ok", "version": config.APP_VERSION}


@app.get("/api/readyz")
def readyz():
    try:
        with db.api_tx() as conn:
            conn.execute("SELECT 1")
    except Exception:
        raise HTTPException(503, "Database is not ready") from None
    return {"status": "ready"}


if __name__ == "__main__":
    import uvicorn

    log.setup("api")
    metrics.serve()
    uvicorn.run(app, host="0.0.0.0", port=8000, log_config=None, access_log=False,
                server_header=False)
