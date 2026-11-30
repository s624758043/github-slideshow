from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.infrastructure.db import get_engine, get_session_factory, init_db

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "data" / "fixtures" / "tests"
SANDBOX = ROOT / "data" / "imports" / "sandbox"


@pytest.fixture()
def session() -> Session:
    engine = get_engine("sqlite:///:memory:")
    init_db(engine)
    factory = get_session_factory(engine)
    db = factory()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def fixtures_complete() -> Path:
    return FIXTURES / "complete"


@pytest.fixture()
def fixtures_incomplete() -> Path:
    return FIXTURES / "incomplete"


@pytest.fixture()
def sandbox_dir() -> Path:
    return SANDBOX
