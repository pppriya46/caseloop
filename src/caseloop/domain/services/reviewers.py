"""Reviewer sign-in.

Two kinds of bearer token are accepted:
- a session token from email + password sign-in (POST /auth/login):
  "s1.<reviewer id>.<expiry unix time>.<signature>", signed with a key derived
  from ATTEMPT_TOKEN_SECRET and valid for SESSION_HOURS. Nothing is stored for
  it, so signing out only discards it on the client (a known limitation: a
  stolen session token stays valid until it expires).
- a long-lived random token from scripts/seed_reviewer.py. Only its sha256 is stored.

Passwords are stored only as scrypt hashes (Python standard library).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from caseloop.core import config
from caseloop.db.models import Reviewer
from caseloop.domain.errors import InvalidInput, NotFound

SESSION_PREFIX = "s1"
MIN_PASSWORD_LENGTH = 8
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


# ------------------------------------------------------------------ passwords


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${b64(salt)}${b64(digest)}"


def verify_password(password: str, stored: str | None) -> bool:
    try:
        algo, n, r, p, salt, digest = (stored or "").split("$")
        if algo != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt),
                                n=int(n), r=int(r), p=int(p), dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def normalize_email(email: str) -> str:
    email = (email or "").strip().lower()
    if "@" not in email or email.startswith("@") or email.endswith("@") or " " in email:
        raise InvalidInput("enter a valid email address")
    return email


# ------------------------------------------------------------- legacy tokens


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_reviewer(session: Session, name: str, *, email: str | None = None,
                    password: str | None = None) -> tuple[Reviewer, str]:
    """Returns the reviewer and a plain long-lived token (it cannot be recovered later).
    With email and password, the reviewer can also sign in on the login page."""
    if (email is None) != (password is None):
        raise InvalidInput("give both an email and a password, or neither")
    if password is not None and len(password) < MIN_PASSWORD_LENGTH:
        raise InvalidInput(f"the password needs at least {MIN_PASSWORD_LENGTH} characters")
    if not name or not name.strip():
        raise InvalidInput("give the reviewer a name")
    token = secrets.token_urlsafe(32)
    reviewer = Reviewer(name=name.strip(), token_hash=hash_token(token),
                        email=normalize_email(email) if email is not None else None,
                        password_hash=hash_password(password) if password is not None else None)
    session.add(reviewer)
    session.commit()
    return reviewer, token


def set_password(session: Session, email: str, password: str) -> Reviewer:
    """Administrator reset: give the reviewer with this email a new password.
    Session tokens issued before stay valid until they expire (they are not stored)."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise InvalidInput(f"the password needs at least {MIN_PASSWORD_LENGTH} characters")
    email = normalize_email(email)
    reviewer = session.scalars(select(Reviewer).where(Reviewer.email == email)).first()
    if reviewer is None:
        raise NotFound(f"no reviewer with the email {email}")
    reviewer.password_hash = hash_password(password)
    session.commit()
    return reviewer


# ----------------------------------------------------------- session tokens


@dataclass(frozen=True)
class SessionToken:
    token: str
    expires_at: int  # unix time


def _session_key() -> bytes:
    return hmac.new(config.ATTEMPT_TOKEN_SECRET.encode(), b"reviewer-session-v1",
                    hashlib.sha256).digest()


def _sign(payload: str) -> str:
    return hmac.new(_session_key(), payload.encode(), hashlib.sha256).hexdigest()


def issue_session(reviewer_id: uuid.UUID, *, hours: float | None = None,
                  now: float | None = None) -> SessionToken:
    expires = int((now if now is not None else time.time())
                  + 3600 * (hours if hours is not None else config.SESSION_HOURS))
    payload = f"{SESSION_PREFIX}.{reviewer_id}.{expires}"
    return SessionToken(f"{payload}.{_sign(payload)}", expires)


def _reviewer_id_from_session(token: str, now: float | None = None) -> uuid.UUID | None:
    try:
        prefix, raw_id, expires, sig = token.split(".")
        if prefix != SESSION_PREFIX:
            return None
        if not hmac.compare_digest(sig, _sign(f"{prefix}.{raw_id}.{expires}")):
            return None
        if int(expires) < (now if now is not None else time.time()):
            return None
        return uuid.UUID(raw_id)
    except ValueError:
        return None


def sign_in(session: Session, email: str, password: str) -> tuple[Reviewer, SessionToken] | None:
    """None for an unknown email or a wrong password (the caller says the same for both)."""
    try:
        email = normalize_email(email)
    except InvalidInput:
        return None
    reviewer = session.scalars(select(Reviewer).where(Reviewer.email == email)).first()
    if reviewer is None:
        verify_password(password, hash_password("timing-equaliser"))  # same work either way
        return None
    if not verify_password(password, reviewer.password_hash):
        return None
    return reviewer, issue_session(reviewer.id)


def reviewer_for_token(session: Session, token: str | None) -> Reviewer | None:
    if not token:
        return None
    if token.startswith(f"{SESSION_PREFIX}."):
        reviewer_id = _reviewer_id_from_session(token)
        return session.get(Reviewer, reviewer_id) if reviewer_id else None
    return session.scalars(select(Reviewer).where(Reviewer.token_hash == hash_token(token))).first()
