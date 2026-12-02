"""Email + password sign-in, session tokens, and the old long-lived tokens."""

from __future__ import annotations

import contextlib
import uuid

import pytest
from fastapi.testclient import TestClient

from caseloop.apps.api.main import LoginLimiter, create_app
from caseloop.domain.errors import InvalidInput
from caseloop.domain.services import reviewers
from caseloop.domain.services.reviewers import create_reviewer, issue_session

PASSWORD = "correct horse battery"


@pytest.fixture
def client(seeded, storage):
    app = create_app(session_scope=lambda: contextlib.nullcontext(seeded), storage=storage,
                     seed_on_startup=False)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def priya(seeded):
    reviewer, token = create_reviewer(seeded, "Priya", email="Priya@Example.com", password=PASSWORD)
    return reviewer, token


def login(client, email, password):
    return client.post("/auth/login", json={"email": email, "password": password})


def test_sign_in_and_use_the_session_token(client, priya):
    r = login(client, "  priya@EXAMPLE.com ", PASSWORD)  # email is case-insensitive
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reviewer"] == {"id": str(priya[0].id), "name": "Priya", "email": "priya@example.com"}
    assert body["token"].startswith("s1.")
    auth = {"Authorization": f"Bearer {body['token']}"}
    assert client.get("/me", headers=auth).json()["email"] == "priya@example.com"
    assert client.get("/cases", headers=auth).status_code == 200


def test_wrong_password_and_unknown_email_look_the_same(client, priya):
    a = login(client, "priya@example.com", "wrong password")
    b = login(client, "nobody@example.com", PASSWORD)
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json() == {"detail": "wrong email or password"}


def test_old_long_lived_token_still_works(client, priya):
    assert client.get("/me", headers={"Authorization": f"Bearer {priya[1]}"}).status_code == 200


def test_tampered_and_expired_sessions_are_refused(client, priya):
    good = issue_session(priya[0].id).token
    prefix, rid, expires, sig = good.split(".")
    for bad in (f"{prefix}.{rid}.{int(expires) + 999}.{sig}",          # longer expiry, old signature
                f"{prefix}.{uuid.uuid4()}.{expires}.{sig}",            # someone else's id
                issue_session(priya[0].id, hours=-1).token,            # expired
                "s1.garbage"):
        assert client.get("/me", headers={"Authorization": f"Bearer {bad}"}).status_code == 401


def test_repeated_failures_are_slowed_down(client, priya):
    for _ in range(LoginLimiter.MAX_FAILURES):
        assert login(client, "priya@example.com", "nope nope").status_code == 401
    r = login(client, "priya@example.com", PASSWORD)  # even the right password waits
    assert r.status_code == 429


def test_passwords_are_hashed_and_rules_apply(seeded, priya):
    reviewer = priya[0]
    assert PASSWORD not in (reviewer.password_hash or "")
    assert reviewers.verify_password(PASSWORD, reviewer.password_hash)
    with pytest.raises(InvalidInput, match="at least"):
        create_reviewer(seeded, "Short", email="s@example.com", password="short")
    with pytest.raises(InvalidInput, match="both"):
        create_reviewer(seeded, "Half", email="h@example.com")
    with pytest.raises(InvalidInput, match="valid email"):
        create_reviewer(seeded, "Bad", email="not-an-email", password=PASSWORD)


def test_administrator_password_reset(client, seeded, priya):
    from caseloop.domain.errors import NotFound
    from caseloop.domain.services.reviewers import set_password

    set_password(seeded, "PRIYA@example.com", "a brand new password")
    assert login(client, "priya@example.com", PASSWORD).status_code == 401
    assert login(client, "priya@example.com", "a brand new password").status_code == 200
    with pytest.raises(InvalidInput, match="at least"):
        set_password(seeded, "priya@example.com", "short")
    with pytest.raises(NotFound):
        set_password(seeded, "nobody@example.com", "long enough pw")
