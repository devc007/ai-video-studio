from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException, Request
from psycopg.errors import UniqueViolation

from . import config
from .db import tx

COOKIE = "session"
hasher = PasswordHasher()
# Used when the email does not exist, so that both cases take the same time.
DUMMY_HASH = hasher.hash("not-a-real-password")


def _secret() -> str:
    secret = config.required("JWT_SECRET")
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET must have 32 characters or more")
    return secret


def signup(email: str, password: str) -> dict | None:
    password_hash = hasher.hash(password)
    try:
        with tx() as conn:
            user = conn.execute(
                "INSERT INTO users (email, password_hash) VALUES (%s, %s) RETURNING id, email, role",
                (email.lower(), password_hash),
            ).fetchone()
            conn.execute(
                "INSERT INTO credit_accounts (user_id, available) VALUES (%s, %s)",
                (user["id"], config.SIGNUP_CREDITS),
            )
            if config.SIGNUP_CREDITS:
                conn.execute(
                    "INSERT INTO credit_ledger (user_id, entry_type, amount) VALUES (%s, 'grant', %s)",
                    (user["id"], config.SIGNUP_CREDITS),
                )
            return user
    except UniqueViolation:
        return None


def login(email: str, password: str) -> dict | None:
    with tx() as conn:
        user = conn.execute(
            "SELECT id, email, role, password_hash FROM users WHERE email = %s", (email.lower(),)
        ).fetchone()
    try:
        hasher.verify(user["password_hash"] if user else DUMMY_HASH, password)
    except VerificationError:
        return None
    return user


def token(user: dict) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": str(user["id"]), "iat": now, "exp": now + timedelta(hours=config.SESSION_HOURS)},
        _secret(), algorithm="HS256",
    )


def current_user(request: Request) -> dict:
    """FastAPI dependency. Role and credits come from the database, not from the token."""
    try:
        claims = jwt.decode(request.cookies.get(COOKIE, ""), _secret(), algorithms=["HS256"],
                            options={"require": ["exp", "sub"]})
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Log in first") from None
    with tx() as conn:
        user = conn.execute(
            """SELECT u.id, u.email, u.role, a.available, a.reserved
               FROM users u JOIN credit_accounts a ON a.user_id = u.id WHERE u.id = %s""",
            (claims["sub"],),
        ).fetchone()
    if user is None:
        raise HTTPException(401, "Log in first")
    request.state.user_id = str(user["id"])
    return user
