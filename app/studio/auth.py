from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException, Request
from psycopg.errors import UniqueViolation

from . import config
from .db import api_tx, user_tx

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
        with api_tx() as conn:
            row = conn.execute("SELECT auth_signup(%s, %s, %s) AS id",
                               (email.lower(), password_hash, config.SIGNUP_CREDITS)).fetchone()
    except UniqueViolation:
        return None
    return {"id": row["id"], "email": email.lower(), "token_version": 1}


def login(email: str, password: str) -> dict | None:
    with api_tx() as conn:
        user = conn.execute("SELECT * FROM auth_find(%s)", (email.lower(),)).fetchone()
    try:
        hasher.verify(user["password_hash"] if user else DUMMY_HASH, password)
    except VerificationError:
        return None
    return user


def logout(user_id: str) -> None:
    with api_tx() as conn:
        conn.execute("SELECT auth_logout(%s)", (user_id,))


def token(user: dict) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": str(user["id"]), "ver": user["token_version"], "iat": now,
         "exp": now + timedelta(hours=config.SESSION_HOURS)},
        _secret(), algorithm="HS256",
    )


def current_user(request: Request) -> dict:
    """FastAPI dependency. Role and credits come from the database, not from the token."""
    denied = HTTPException(401, "Log in first")
    try:
        claims = jwt.decode(request.cookies.get(COOKIE, ""), _secret(), algorithms=["HS256"],
                            options={"require": ["exp", "sub", "ver"]})
    except jwt.InvalidTokenError:
        raise denied from None
    with user_tx(claims["sub"]) as conn:
        user = conn.execute(
            """SELECT u.*, a.available, a.reserved FROM auth_session(%s) u
               JOIN credit_accounts a ON a.user_id = u.id""", (claims["sub"],)).fetchone()
    if user is None or user["token_version"] != claims["ver"]:
        raise denied
    request.state.user_id = str(user["id"])
    return user
