"""Bot and abuse controls that need to know the user or the account. Nginx does the rest."""
import hashlib
import hmac
import logging
import secrets
import time

from redis.exceptions import RedisError

from . import config, log
from .queueing import redis

CHALLENGE_SECONDS = 300


def _sign(value: str) -> str:
    key = config.required("JWT_SECRET").encode()
    return hmac.new(key, b"challenge:" + value.encode(), hashlib.sha256).hexdigest()


def new_challenge() -> str:
    value = f"{int(time.time())}.{secrets.token_hex(12)}"
    return f"{value}.{_sign(value)}"


def challenge_ok(challenge: str, answer: str) -> bool:
    """Each sign-up costs the client some computing time, and each challenge works once."""
    value, _, signature = challenge.rpartition(".")
    if not hmac.compare_digest(signature.encode(), _sign(value).encode()):
        return False
    if time.time() - int(value.split(".")[0]) > CHALLENGE_SECONDS:
        return False
    digest = hashlib.sha256(f"{challenge}:{answer}".encode()).digest()
    if int.from_bytes(digest, "big") >> (256 - config.SIGNUP_POW_BITS):
        return False
    return bool(redis().set(f"challenge:{value}", 1, nx=True, ex=CHALLENGE_SECONDS))


def _login_key(email: str) -> str:
    return "login:" + hashlib.sha256(email.lower().encode()).hexdigest()


def login_blocked(email: str) -> bool:
    try:
        return int(redis().get(_login_key(email)) or 0) >= config.LOGIN_FAILURES_MAX
    except RedisError:
        # Users can log in when Redis is down. The Nginx limit still works.
        log.event("login_limit_unavailable", logging.ERROR)
        return False


def login_result(email: str, ok: bool) -> None:
    try:
        key = _login_key(email)
        if ok:
            redis().delete(key)
        elif redis().incr(key) == 1:
            redis().expire(key, 900)
    except RedisError:
        log.event("login_limit_unavailable", logging.ERROR)


def templates_allowed(user_id: str, template_ids: list[str]) -> bool:
    """Limit how many different templates one user can read in one hour."""
    if not config.TEMPLATES_PER_HOUR:
        return True
    key = f"templates:{user_id}:{int(time.time() // 3600)}"
    new = [i for i, seen in zip(template_ids, redis().smismember(key, template_ids)) if not seen] \
        if template_ids else []
    if redis().scard(key) + len(new) > config.TEMPLATES_PER_HOUR:
        return False
    if new:
        redis().sadd(key, *new)
        redis().expire(key, 3700)
    return True
