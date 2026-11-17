"""Shared test fixtures.

Integration tests use a separate `caseloop_test` database in the same Postgres
container, migrated with Alembic (so the migration itself is tested too).
Each test runs inside a transaction that is rolled back afterwards.
"""

from __future__ import annotations

import subprocess
import sys

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from caseloop.core import config
from caseloop.db.session import make_engine

TEST_DB = "caseloop_test"


@pytest.fixture(autouse=True)
def _never_use_real_model(monkeypatch):
    """Tests never call a real model, never see the API key and never write to
    replay/, whatever .env says (e.g. MODEL_BACKEND=gemini while doing a live demo)."""
    monkeypatch.setattr(config, "MODEL_BACKEND", "fake")
    monkeypatch.setattr(config, "GEMINI_API_KEY", None)
    monkeypatch.setattr(config, "REPLAY_DIR", None)


def _test_db_url() -> str:
    return make_url(config.DATABASE_URL).set(database=TEST_DB).render_as_string(
        hide_password=False
    )


@pytest.fixture(scope="session")
def test_db_url() -> str:
    admin_url = make_url(config.DATABASE_URL).set(database="postgres")
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {TEST_DB}"))
    admin.dispose()

    url = _test_db_url()
    subprocess.run(
        [sys.executable, "-m", "alembic", "-x", f"db_url={url}", "upgrade", "head"],
        check=True,
        capture_output=True,
    )
    return url


@pytest.fixture(scope="session")
def engine(test_db_url):
    eng = make_engine(test_db_url)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine):
    """A session whose work is always rolled back at the end of the test."""
    conn = engine.connect()
    trans = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        trans.rollback()
        conn.close()
