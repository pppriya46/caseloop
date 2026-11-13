"""Reviewer logins: a random bearer token per reviewer. Only its sha256 is stored."""

from __future__ import annotations

import hashlib
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from caseloop.db.models import Reviewer


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_reviewer(session: Session, name: str) -> tuple[Reviewer, str]:
    """Returns the reviewer and the plain token. The token cannot be recovered later."""
    token = secrets.token_urlsafe(32)
    reviewer = Reviewer(name=name.strip(), token_hash=hash_token(token))
    session.add(reviewer)
    session.commit()
    return reviewer, token


def reviewer_for_token(session: Session, token: str | None) -> Reviewer | None:
    if not token:
        return None
    return session.scalars(select(Reviewer).where(Reviewer.token_hash == hash_token(token))).first()
