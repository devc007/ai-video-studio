import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import api_metrics, auth, config, db, jobs, log, metrics, queueing


@asynccontextmanager
async def lifespan(_: FastAPI):
    auth._secret()  # stop at startup if the secret is missing or weak
    db.pool()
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


class Credentials(BaseModel):
    email: str = Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=10, max_length=128)


class GenerateRequest(BaseModel):
    prompt: str = Field(min_length=3, max_length=500)


def _start_session(response: Response, user: dict) -> dict:
    response.set_cookie(auth.COOKIE, auth.token(user), max_age=config.SESSION_HOURS * 3600,
                        httponly=True, samesite="strict", secure=config.COOKIE_SECURE, path="/api")
    return {"email": user["email"]}


@app.post("/api/signup", status_code=201)
def signup(body: Credentials, response: Response):
    user = auth.signup(body.email, body.password)
    if user is None:
        raise HTTPException(409, "This email is already in use")
    api_metrics.SIGNUPS.inc()
    return _start_session(response, user)


@app.post("/api/login")
def login(body: Credentials, response: Response):
    user = auth.login(body.email, body.password)
    if user is None:
        raise HTTPException(401, "Wrong email or password")
    api_metrics.LOGINS.inc()
    return _start_session(response, user)


@app.post("/api/logout", status_code=204)
def logout(response: Response):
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
        job, created = jobs.create(user["id"], body.prompt, idempotency_key, request_id)
    except jobs.InsufficientCredits:
        raise HTTPException(402, "Not enough credits") from None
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


@app.get("/api/jobs/{job_id}")
def get_job(job_id: uuid.UUID, user: User):
    job = jobs.get_for_user(job_id, user["id"])
    if job is None:
        # The same answer for "does not exist" and "belongs to another user"
        raise HTTPException(404, "Job not found")
    return job


@app.get("/api/healthz")
def healthz():
    return {"status": "ok", "version": config.APP_VERSION}


@app.get("/api/readyz")
def readyz():
    try:
        with db.tx() as conn:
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
