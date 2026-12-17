"""Phase 2 immutable storage and independently pinned launch authorization."""

import csv
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing, contextmanager
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from app.application import rc050_config, rc050_inputs, rc050_model, rc050_source_evidence
from app.application.rc050_inputs import canonical, clock, digest, iso

APP = Path(__file__).resolve().parents[3]
POLICY = APP / "configs/protocols/v050-rc-phase2.v1.json"
REGISTRY = APP / "configs/sources/v050-rc-sources.v1.json"
TASKS = ("fixtures", "predict", "results", "quality", "evaluate", "sync")
DIRS = ("raw_sources", "fixtures", "predictions", "settlements", "evaluations", "ledger", "manifests")
STATE_ID = 0x52433330
STORAGE_SCHEMA = "rc050-phase3-storage-v1"
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
SID = re.compile(r"S-\d+(?:-\d+){2,15}\Z", re.I)
SHA = re.compile(r"[a-f0-9]{64}\Z")


def json_bytes(value):
    return canonical(value).encode("utf-8")


def obj_sha(value):
    return digest(json_bytes(value))


def load_json(path):
    return json.loads(path.read_bytes(), object_pairs_hook=rc050_config._unique_pairs)


def atomic_bytes(path, raw):
    """Same-volume NTFS/POSIX hard link publishes complete bytes without overwrite."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("SYMLINK_AT_IMMUTABLE_ARTIFACT")
    if path.exists():
        if not path.is_file() or path.read_bytes() != raw:
            raise ValueError(f"IMMUTABLE_ARTIFACT_CONFLICT: {path.name}")
        return False
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".tmp-", delete=False) as handle:
            temp = Path(handle.name)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temp, path)
        except FileExistsError:
            if not path.is_file() or path.is_symlink() or path.read_bytes() != raw:
                raise ValueError(f"IMMUTABLE_ARTIFACT_CONFLICT: {path.name}")
            return False
        if os.name == "posix":
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        return True
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def put_json(path, value):
    return atomic_bytes(path, json_bytes(value))


def checked_child(base, *parts):
    path = base.joinpath(*parts)
    if path.resolve() != path or not path.is_relative_to(base):
        raise ValueError("PHASE2_PATH_ESCAPES_APPROVED_ROOT")
    return path


def _absolute(path):
    p = Path(path)
    if not p.is_absolute() or p != p.resolve() or not p.is_dir():
        raise ValueError("USE_EXISTING_ABSOLUTE_NON_SYMLINK_DIRECTORY")
    return p


def init_storage(root, *, mode, storage_id):
    """Explicit local provisioning only; never repurpose an existing nonempty root."""
    root = _absolute(root)
    if mode not in {"formal", "synthetic"} or not TAG.fullmatch(storage_id) or any(root.iterdir()):
        raise ValueError("PHASE2_STORAGE_MUST_BE_EMPTY_AND_DEDICATED")
    for dirname in DIRS:
        (root / dirname).mkdir()
    marker = {"schema": STORAGE_SCHEMA, "storage_id": storage_id,
              "mode": mode, "root": str(root)}
    put_json(root / "manifests/storage.json", marker)
    with state(root, initialize=True):
        pass
    return {"marker_sha256": obj_sha(marker), **marker}


@contextmanager
def state(root, *, initialize=False, readonly=False):
    path = checked_child(root, "ledger", "phase2.sqlite3")
    if initialize:
        with path.open("xb"):
            pass
    db = sqlite3.connect(path.as_uri() + ("?mode=ro" if readonly else "?mode=rw"), uri=True, timeout=30)
    try:
        if initialize:
            db.execute(f"PRAGMA application_id={STATE_ID}")
            for table, definition in {
                "batches": "seq INTEGER PRIMARY KEY, receipt TEXT UNIQUE NOT NULL, body TEXT NOT NULL",
                "line_seals": "line TEXT PRIMARY KEY CHECK(line IN ('hda','score','totals')), body TEXT NOT NULL",
                "reports": "line TEXT PRIMARY KEY CHECK(line IN ('hda','score','totals')), body TEXT NOT NULL",
            }.items():
                db.execute(f"CREATE TABLE {table} ({definition})")
                for action in ("UPDATE", "DELETE"):
                    db.execute(f"CREATE TRIGGER {table}_{action} BEFORE {action} ON {table} "
                               "BEGIN SELECT RAISE(ABORT,'immutable Phase2'); END")
            db.commit()
        if db.execute("PRAGMA application_id").fetchone()[0] != STATE_ID:
            raise ValueError("NOT_PHASE3_STATE_NO_MIGRATION")
        db.execute("PRAGMA recursive_triggers=ON")
        yield db
    finally:
        db.close()


def source_enrollments(root, protocol_sha, *, new_scope=None, auth_sha=None, at=None):
    """Local append-only source scope with trusted observed activation, not backdating."""
    path = checked_child(root, "ledger", "qualified-sources.sqlite3")
    uri = path.as_uri() + ("?mode=ro" if new_scope is None else "?mode=rwc")
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db, db:
        db.execute("PRAGMA recursive_triggers=ON")
        if new_scope is not None:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS enrolled (league TEXT PRIMARY KEY, body TEXT NOT NULL)")
            for action in ("UPDATE", "DELETE"):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS enrolled_{action} BEFORE {action} ON enrolled "
                           "BEGIN SELECT RAISE(ABORT,'immutable qualified sources'); END")
        rows = [json.loads(body) for (body,) in db.execute("SELECT body FROM enrolled")]
        if any(row["protocol_sha256"] != protocol_sha for row in rows):
            raise ValueError("PHASE2_REGISTRATION_PROTOCOL_MISMATCH")
        existing = {tuple(row["source"]): row for row in rows}
        if new_scope is not None:
            if not existing.keys() <= new_scope.keys() or any(
                new_scope[key] != row["mapping"] for key, row in existing.items()
            ):
                raise ValueError("PHASE2_QUALIFICATIONS_APPEND_ONLY")
            if any(clock(row["effective_at"]) > at for row in rows):
                raise ValueError("PHASE2_CLOCK_BEFORE_QUALIFICATION")
            for key, mapping in sorted(new_scope.items()):
                if key in existing:
                    continue
                row = {"source": list(key), "mapping": mapping, "protocol_sha256": protocol_sha,
                       "effective_at": iso(at), "authorization_sha256": auth_sha}
                db.execute("INSERT INTO enrolled VALUES(?,?)", (canonical(key[:2]), canonical(row)))
                existing[key] = row
        return existing


def windows_sid():
    if sys.platform != "win32":
        raise ValueError("FORMAL_SCHEDULER_REQUIRES_WINDOWS")
    # Do not let a caller-controlled SystemRoot or PATH replace the identity tool.
    import ctypes

    system = ctypes.create_unicode_buffer(32768)
    if not 0 < ctypes.windll.kernel32.GetSystemDirectoryW(system, len(system)) < len(system):
        raise ValueError("WINDOWS_SYSTEM_DIRECTORY_UNVERIFIED")
    program = Path(system.value) / "whoami.exe"
    text = subprocess.run([str(program), "/user", "/fo", "csv", "/nh"],
                          check=True, capture_output=True, text=True, timeout=15).stdout
    sid = next(csv.reader(text.splitlines()))[1]
    if not SID.fullmatch(sid):
        raise ValueError("WINDOWS_TASK_SID_UNVERIFIED")
    return sid.upper()


def runtime_manifest():
    _, _, phase1_configs = rc050_config.load_config()
    paths = [
        POLICY, APP / "scripts/v050_rc_phase2.py",
        *sorted((APP / "backend/app/application").glob("rc050_phase2*.py")),
        *sorted((APP / "backend/app/application").glob("rc050_htft*.py")),
        Path(rc050_inputs.__file__), Path(rc050_model.__file__), Path(rc050_config.__file__),
        *[APP / f"backend/app/domain/{name}.py" for name in ("htft", "markets", "poisson", "strength")],
        APP / "backend/app/application/predict.py",
    ]
    paths += [APP / "backend/app/application" / f"{name}.py" for name in
              ("rc050_source_evidence", "rc050_jleague_cards", "rc050_source_bridge")]
    private_runner = APP / "scripts/v050_rc_htft_private.py"
    if private_runner.is_file():
        paths.append(private_runner)
    files = {p.relative_to(APP).as_posix(): digest(p.read_bytes()) for p in paths}
    if REGISTRY.is_file():
        files["configs/sources/v050-rc-sources.v1.json"] = digest(REGISTRY.read_bytes())
    try:
        timezone_data = version("tzdata")
    except PackageNotFoundError:
        timezone_data = "system"
    return {"files": files, "python": sys.version.split()[0], "numpy": version("numpy"),
            "sqlite": sqlite3.sqlite_version, "tzdata": timezone_data,
            "phase1_configs": {name: v["sha256"] for name, v in phase1_configs.items()}}


def _disjoint(*paths):
    return not any(p.is_relative_to(q) for i, p in enumerate(paths)
                   for j, q in enumerate(paths) if i != j)


def authorize(path, task, now, *, windows_capture=False):
    """No production task starts unless a trusted approval and OS identity both match."""
    raw = Path(path).read_bytes()
    if digest(raw) != os.environ.get("FOOTBALL_RC050_AUTH_SHA256"):
        raise ValueError("PHASE2_AUTHORIZATION_SHA256_MISMATCH")
    reg = json.loads(raw, object_pairs_hook=rc050_config._unique_pairs)
    auth_sha = digest(raw)
    if (reg.get("schema") != "rc050-phase2-registration-v1" or reg.get("mode") != "formal"
            or reg.get("launch_authorized") is not True
            or not TAG.fullmatch(reg.get("registration_id") or "")
            or not clock(reg["approved_at"]) <= now < clock(reg["valid_until"])):
        raise ValueError("PHASE2_NOT_LAUNCH_AUTHORIZED")
    if set(reg["tasks"]) != set(TASKS) or any(
        type(grant.get("authorized")) is not bool
        or (grant["authorized"] and not SID.fullmatch(grant.get("windows_sid") or ""))
        for grant in reg["tasks"].values()
    ):
        raise ValueError("PHASE2_TASK_AUTHORIZATION_REGISTRY_INVALID")
    grants = {name: grant["windows_sid"].upper() for name, grant in reg["tasks"].items()
              if grant["authorized"]}
    if task not in grants:
        raise ValueError("PHASE2_TASK_NOT_AUTHORIZED")
    if grants.get("predict") and grants["predict"] in {grants.get(name)
                                                       for name in ("sync", "results", "evaluate")}:
        raise ValueError("PHASE2_PREDICTION_SID_MUST_BE_ISOLATED")
    if windows_sid() != grants[task]:
        raise ValueError("PHASE2_TASK_PRINCIPAL_MISMATCH")
    runtime = runtime_manifest()
    if obj_sha(runtime) != reg["runtime_sha256"]:
        raise ValueError("PHASE2_RUNTIME_HASH_CHANGED")
    if digest(REGISTRY.read_bytes()) != reg["source_registry_sha256"]:
        raise ValueError("PHASE2_SOURCE_REGISTRY_HASH_CHANGED")
    catalogue = rc050_source_evidence.load_registry(REGISTRY)
    candidates = {(r["country"], r["league_id"], r["source_name"]):
                  rc050_source_evidence.official_host(r["official_url"]) for r in catalogue["candidates"]}
    root, landing, trust = (_absolute(reg["storage"][k]) for k in ("root", "landing_root", "trust_root"))
    if not _disjoint(root, landing, trust, APP):
        raise ValueError("PHASE2_STORAGE_LANDING_TRUST_MUST_BE_DISJOINT")
    marker_path = checked_child(root, "manifests", "storage.json")
    marker = load_json(marker_path)
    if (digest(marker_path.read_bytes()) != reg["storage"]["marker_sha256"]
            or marker != {"schema": STORAGE_SCHEMA, "storage_id": marker.get("storage_id"),
                          "mode": "formal", "root": str(root)}):
        raise ValueError("PHASE2_STORAGE_REGISTRATION_MISMATCH")
    if any(not checked_child(root, dirname).is_dir() for dirname in DIRS):
        raise ValueError("PHASE2_STORAGE_INCOMPLETE")
    qualified = {}
    for row in reg["qualified"]:
        key = (row["country"], row["league_id"], row["source_name"])
        if (not all(isinstance(v, str) and v and v == v.strip() for v in key)
                or not TAG.fullmatch(key[2]) or row.get("status") != "qualified"
                or not SHA.fullmatch(row.get("qualification_evidence_sha256") or "")
                or not row.get("hosts") or any(not re.fullmatch(r"[a-z0-9.-]+", h) for h in row["hosts"])
                or any(old[:2] == key[:2] for old in qualified)):
            raise ValueError("PHASE2_INVALID_QUALIFIED_SOURCE_MAPPING")
        if key[2] == catalogue["windows_local_channel"]["source_name"]:
            official = catalogue["windows_local_channel"]["official_host"]
            if any(host != official and not host.endswith("." + official) for host in row["hosts"]):
                raise ValueError("PHASE2_WINDOWS_HOST_OUTSIDE_REGISTERED_CHANNEL")
        elif key not in candidates or candidates[key] not in row["hosts"]:
            raise ValueError("PHASE2_QUALIFICATION_NOT_BOUND_TO_SOURCE_CATALOGUE")
        qualified[key] = row
    if not qualified:
        raise ValueError("PHASE2_AT_LEAST_ONE_QUALIFIED_SOURCE_REQUIRED")
    for (country, league, source), row in qualified.items():
        sha = row["qualification_evidence_sha256"]
        approval_path = checked_child(trust, "qualifications", f"{sha}.json")
        proof = load_json(approval_path)
        references = proof.get("evidence_references")
        verified_fields = proof.get("verified_fields")
        if (digest(approval_path.read_bytes()) != sha or proof.get("schema") != "rc050-phase2-qualification-v1"
                or proof.get("status") != "qualified" or
                (proof.get("country"), proof.get("league_id"), proof.get("source_name")) != (country, league, source)
                or proof.get("hosts") != row["hosts"]
                or not isinstance(references, list) or not references
                or any(not isinstance(ref, str) or not ref.strip() for ref in references)
                or not isinstance(verified_fields, dict)
                or set(verified_fields) != set(catalogue["required_fields"])
                or any(ref not in references for ref in verified_fields.values())
                or clock(proof["verified_at"]) > now):
            raise ValueError("PHASE2_QUALIFICATION_PROOF_MISMATCH")
    if windows_capture:
        if (task != "sync" or reg.get("windows_capture") != {"authorized": True, "source_id": "zqszsc-page"}
                or not any(key[2] == "sporttery_windows" and "www.sporttery.cn" in row["hosts"]
                           for key, row in qualified.items())):
            raise ValueError("PHASE2_WINDOWS_CAPTURE_NOT_EXPLICITLY_AUTHORIZED")
    else:
        put_json(checked_child(root, "manifests", "authorizations", f"{auth_sha}.json"),
                 {"registration_id": reg["registration_id"], "sha256": auth_sha,
                  "approved_at": reg["approved_at"], "valid_until": reg["valid_until"],
                  "authorized_tasks": reg["tasks"]})
    return root, landing, trust, qualified, auth_sha, runtime


def audit(root, task, now, status, detail):
    row = {"at": iso(now), "task": task, "status": status, "detail": detail}
    folder = "alerts" if status == "FAILED" else "events"
    key = obj_sha(row)
    put_json(checked_child(root, "ledger", folder, task, f"{key}.json"), row)
    if folder == "alerts":
        put_json(checked_child(root, "ledger", "events", task, f"{key}.json"), row)
    return row
