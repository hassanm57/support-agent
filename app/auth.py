"""Signed cookies for visitors and admins, plus in-memory rate limits (one API process)."""

import hmac
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from threading import Lock
from typing import Annotated
from uuid import uuid4

from fastapi import Cookie, Depends, HTTPException, Response
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.config import get_settings

VISITOR, ADMIN = "sd_visitor", "sd_admin"
MAX_AGE = 60 * 60 * 24


@dataclass
class Visitor:
    session_id: str
    customer_id: str | None


def _signer(kind: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().session_secret.get_secret_value(), salt=kind)


def _read(kind: str, value: str | None) -> dict | None:
    try:
        return _signer(kind).loads(value, max_age=MAX_AGE) if value else None
    except BadSignature:
        return None


def set_cookie(response: Response, kind: str, data: dict) -> None:
    response.set_cookie(
        kind,
        _signer(kind).dumps(data),
        max_age=MAX_AGE,
        httponly=True,
        samesite="strict",
        secure=get_settings().cookie_secure,
    )


def new_visitor(response: Response, customer_id: str | None = None, sid: str | None = None) -> None:
    set_cookie(response, VISITOR, {"sid": sid or str(uuid4()), "customer": customer_id})


def matches(given: str, expected: str) -> bool:
    return hmac.compare_digest(given.encode(), expected.encode())


def visitor(sd_visitor: Annotated[str | None, Cookie()] = None) -> Visitor:
    data = _read(VISITOR, sd_visitor)
    if data is None:
        raise HTTPException(401, "Enter the access code first.")
    return Visitor(data["sid"], data["customer"])


def customer(who: Annotated[Visitor, Depends(visitor)]) -> Visitor:
    if who.customer_id is None:
        raise HTTPException(403, "Choose a customer first.")
    return who


def admin(sd_admin: Annotated[str | None, Cookie()] = None) -> None:
    if _read(ADMIN, sd_admin) is None:
        raise HTTPException(401, "Admin sign-in required.")


class RateLimiter:
    def __init__(self):
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def check(self, key: str, limit: int, seconds: int) -> None:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - seconds:
                hits.popleft()
            if len(hits) >= limit:
                raise HTTPException(429, "Too many requests. Please wait a moment and try again.")
            hits.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()
