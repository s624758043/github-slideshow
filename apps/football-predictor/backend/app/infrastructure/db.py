"""SQLite engine helpers."""

from __future__ import annotations

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def get_engine(url: str = "sqlite:///:memory:") -> Engine:
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, future=True, connect_args=connect_args)

    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _):  # type: ignore[no-untyped-def]
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def get_session_factory(engine: Engine) -> sessionmaker:
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def init_db(engine: Engine) -> None:
    # Import models so metadata is populated
    from app.infrastructure import models  # noqa: F401

    Base.metadata.create_all(engine)
    _add_missing_columns(engine)


_ADDED_COLUMNS = {
    "matches": {
        "fixture_ref": "VARCHAR",
        "fixture_verify_status": "VARCHAR",
        "match_date": "VARCHAR",
    },
}


def _add_missing_columns(engine: Engine) -> None:
    """Older local SQLite files predate some columns; add them in place (no data loss)."""
    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as conn:
        for table, cols in _ADDED_COLUMNS.items():
            have = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            for name, ddl in cols.items():
                if name not in have:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
