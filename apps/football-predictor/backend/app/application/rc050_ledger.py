"""Write-once SQLite ledger for RC evidence and predictions; never opens app.db."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from app.application.rc050_inputs import canonical, digest

APP_ID = 0x52433035
TABLES = {
    "protocol": "id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL",
    "snapshots": "id TEXT PRIMARY KEY, body TEXT NOT NULL",
    "predictions": "id TEXT PRIMARY KEY, body TEXT NOT NULL",
    "settlements": "id TEXT PRIMARY KEY, body TEXT NOT NULL",
    "audits": "id TEXT PRIMARY KEY, body TEXT NOT NULL",
    "cohort_seal": "id TEXT PRIMARY KEY CHECK(id='1'), body TEXT NOT NULL",
    "evaluation": "id TEXT PRIMARY KEY CHECK(id='1'), body TEXT NOT NULL",
}


def _validate_path(path):
    path = Path(path)
    if not path.name.startswith("rc050-") or path.suffix != ".sqlite3" or path.is_symlink():
        raise ValueError("USE_DEDICATED_RC050_SQLITE_PATH")
    return path.resolve()


def initialize(path, protocol):
    path = _validate_path(path)
    # Exclusive filesystem create prevents replacing even a non-RC file.
    with path.open("xb"):
        pass
    with sqlite3.connect(path) as db:
        db.execute(f"PRAGMA application_id={APP_ID}")
        for name, spec in TABLES.items():
            db.execute(f"CREATE TABLE {name} ({spec})")
            for action in ("UPDATE", "DELETE"):
                db.execute(
                    f"CREATE TRIGGER {name}_{action} BEFORE {action} ON {name} "
                    "BEGIN SELECT RAISE(ABORT, 'append-only RC ledger'); END"
                )
        for name in ("snapshots", "predictions", "settlements"):
            db.execute(
                f"CREATE TRIGGER {name}_frozen BEFORE INSERT ON {name} "
                "WHEN EXISTS(SELECT 1 FROM cohort_seal) "
                "BEGIN SELECT RAISE(ABORT, 'sealed RC cohort'); END"
            )
        db.execute("INSERT INTO protocol VALUES (1, ?)", (canonical(protocol),))


@contextmanager
def ledger(path, *, write=False):
    path = _validate_path(path)
    db = sqlite3.connect(path.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True)
    try:
        if db.execute("PRAGMA application_id").fetchone()[0] != APP_ID:
            raise ValueError("NOT_AN_RC050_LEDGER")
        # Also makes INSERT OR REPLACE hit the immutable DELETE trigger.
        db.execute("PRAGMA recursive_triggers=ON")
        yield db
    finally:
        db.close()


def get(db, table, key):
    if table not in TABLES:
        raise ValueError("UNKNOWN_TABLE")
    row = db.execute(f"SELECT body FROM {table} WHERE id=?", (key,)).fetchone()
    return None if row is None else json.loads(row[0])


def objects(db, table):
    if table not in TABLES:
        raise ValueError("UNKNOWN_TABLE")
    return [json.loads(body) for (body,) in db.execute(f"SELECT body FROM {table} ORDER BY id")]


def keyed_objects(db, table):
    if table not in TABLES:
        raise ValueError("UNKNOWN_TABLE")
    return {key: json.loads(body) for key, body in db.execute(f"SELECT id, body FROM {table} ORDER BY id")}


def put(db, table, value, *, key=None):
    if table not in TABLES or table == "protocol":
        raise ValueError("UNKNOWN_WRITE_TABLE")
    body = canonical(value)
    key = digest(body.encode()) if key is None else key
    cur = db.execute(f"INSERT INTO {table} VALUES (?, ?) ON CONFLICT(id) DO NOTHING", (key, body))
    return key, cur.rowcount == 1
