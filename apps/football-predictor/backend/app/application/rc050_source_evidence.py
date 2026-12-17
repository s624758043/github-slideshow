"""Local evidence receipts for the RC source study, not a formal source allowlist."""

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

SCHEMA = "rc050-evidence-v1"
JLEAGUE = "jleague_data_site"
WINDOWS = "sporttery_windows"
J_HOST = "data.j-league.or.jp"
WINDOWS_HOST = "sporttery.cn"
SPORTTERY_METHOD = "windows_local"
PUBLIC_METHOD = "official_public_get"
SYNTHETIC_METHOD = "synthetic"
MAX_RAW = 8 * 1024 * 1024
MAX_MANIFEST = 256 * 1024
MAX_CAPTURES = 64
MAX_RECEIPT_BYTES = 64 * 1024 * 1024
HEX = re.compile(r"[0-9a-f]{64}")
RECEIPT_ID = re.compile(r"[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?")
UTC_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)")
FIELDS = ("source_match_id", "home_team_id", "away_team_id", "season_id", "kickoff_at",
          "ht", "ft_90", "completed_at_90", "version_first_seen_at")
LEGACY_STATUS = "legacy_unverified_provenance"
CAPTURE_KEYS = {"file", "sha256", "size_bytes", "source_name", "source_url", "collected_at", "capture_method"}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def utc(value: str) -> datetime:
    if not isinstance(value, str) or not UTC_TIMESTAMP.fullmatch(value):
        raise ValueError("UTC_TIMESTAMP_REQUIRED")
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() != timedelta(0):
        raise ValueError("UTC_TIMESTAMP_REQUIRED")
    return stamp


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def json_bytes(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def load_json(raw: bytes):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("DUPLICATE_JSON_KEY")
            obj[key] = value
        return obj

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def official_host(url: str) -> str:
    if not isinstance(url, str) or not url.isascii() or any(ord(c) <= 32 for c in url) or "\\" in url:
        raise ValueError("INVALID_SOURCE_URL")
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.fragment
            or parsed.netloc.lower() != parsed.hostname):
        raise ValueError("INVALID_SOURCE_URL")
    return parsed.hostname


def source_url(source: str, url: str) -> None:
    host = official_host(url)
    if source == JLEAGUE and host == J_HOST:
        if re.fullmatch(r"https://data\.j-league\.or\.jp/SFMS02/\?match_card_id=[1-9][0-9]{0,11}", url):
            return
    elif source == WINDOWS and (host == WINDOWS_HOST or host.endswith("." + WINDOWS_HOST)):
        return
    raise ValueError("SOURCE_URL_NOT_APPROVED_FOR_ADAPTER")


def _read(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("EVIDENCE_FILE_UNAVAILABLE")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not raw or len(raw) > limit:
        raise ValueError("EVIDENCE_SIZE_INVALID")
    return raw


def load_registry(path: Path) -> dict:
    doc = load_json(_read(path, MAX_MANIFEST))
    if doc["schema"] != "rc050-source-candidates-v1" or tuple(doc["required_fields"]) != FIELDS:
        raise ValueError("SOURCE_REGISTRY_SCHEMA_INVALID")
    keys, sources = set(), set()
    for candidate in doc["candidates"]:
        identity = (candidate["country"], candidate["league_id"])
        source = candidate["source_name"]
        if (identity in keys or source in sources or source == WINDOWS or candidate["status"] != "blocked"
                or not all(isinstance(s, str) and s.strip() == s and s for s in (*identity, source))
                or candidate["adapter"] != ("jleague_card_probe" if source == JLEAGUE else "review_only")):
            raise ValueError("SOURCE_CANDIDATE_INVALID")
        official_host(candidate["official_url"])
        keys.add(identity)
        sources.add(source)
    if len(keys) < 8 or JLEAGUE not in sources:
        raise ValueError("SOURCE_CANDIDATES_INCOMPLETE")
    if doc["windows_local_channel"] != {
        "source_name": WINDOWS, "official_host": WINDOWS_HOST, "status": "blocked",
        "adapter": "windows_local_import_only",
    } or doc["legacy"] != {"source_name": JLEAGUE, "status": LEGACY_STATUS, "archived_rows": 2307}:
        raise ValueError("SOURCE_CHANNEL_INVALID")
    return doc


def _retention(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 1024:
        raise ValueError("RETENTION_REFERENCE_REQUIRED")
    return value


def _capture(item, source, *, allow_synthetic, now):
    if not isinstance(item, dict) or set(item) != CAPTURE_KEYS or item["source_name"] != source:
        raise ValueError("CAPTURE_CONTRACT_MISMATCH")
    check = item["sha256"]
    if not isinstance(check, str) or not HEX.fullmatch(check) or item["file"] != f"raw/{check}":
        raise ValueError("CAPTURE_PATH_OR_HASH_INVALID")
    size = item["size_bytes"]
    if type(size) is not int or not 1 <= size <= MAX_RAW:
        raise ValueError("EVIDENCE_SIZE_INVALID")
    method = SPORTTERY_METHOD if source == WINDOWS else PUBLIC_METHOD
    if item["capture_method"] != method and not (
        source == JLEAGUE and allow_synthetic and item["capture_method"] == SYNTHETIC_METHOD
    ):
        raise ValueError("CAPTURE_METHOD_INVALID")
    source_url(source, item["source_url"])
    stamp = utc(item["collected_at"])
    if stamp > now:
        raise ValueError("FUTURE_SOURCE_CAPTURE")
    return (item["source_url"], stamp)


@dataclass(frozen=True)
class Evidence:
    manifest: dict
    manifest_raw: bytes
    blobs: dict[str, bytes]

    @property
    def manifest_sha256(self) -> str:
        return sha256(self.manifest_raw)


def _validate(manifest_raw, get_blob, *, expected_manifest_sha256=None, building_windows=False,
              allow_synthetic=False):
    actual = sha256(manifest_raw)
    if expected_manifest_sha256 is not None and expected_manifest_sha256 != actual:
        raise ValueError("MANIFEST_SHA256_MISMATCH")
    doc = load_json(manifest_raw)
    if (not isinstance(doc, dict) or set(doc) != {"schema", "source_name", "retention_reference", "captures"}
            or doc["schema"] != SCHEMA or doc["source_name"] not in (JLEAGUE, WINDOWS)):
        raise ValueError("EVIDENCE_CONTRACT_MISMATCH")
    source = doc["source_name"]
    if source == WINDOWS and expected_manifest_sha256 is None and not building_windows:
        raise ValueError("TRUSTED_WINDOWS_MANIFEST_SHA256_REQUIRED")
    _retention(doc["retention_reference"])
    captures = doc["captures"]
    if not isinstance(captures, list) or not 1 <= len(captures) <= MAX_CAPTURES:
        raise ValueError("CAPTURE_COUNT_INVALID")
    blobs, seen = {}, set()
    now, total = datetime.now(timezone.utc), 0
    for item in captures:
        key = _capture(item, source, allow_synthetic=allow_synthetic, now=now)
        if key in seen:
            raise ValueError("DUPLICATE_OR_AMBIGUOUS_CAPTURE")
        seen.add(key)
        check, size = item["sha256"], item["size_bytes"]
        if check not in blobs:
            total += size
            if total > MAX_RECEIPT_BYTES:
                raise ValueError("EVIDENCE_SIZE_INVALID")
            raw = get_blob(check, size)
            if len(raw) != size or sha256(raw) != check:
                raise ValueError("RAW_SHA256_OR_SIZE_MISMATCH")
            blobs[check] = raw
        elif len(blobs[check]) != size:
            raise ValueError("RAW_SHA256_OR_SIZE_MISMATCH")
    if len({item["capture_method"] for item in captures}) != 1:
        raise ValueError("MIXED_CAPTURE_MODES")
    return Evidence(doc, manifest_raw, blobs)


def verify(manifest: Path, *, expected_manifest_sha256=None, allow_synthetic=False) -> Evidence:
    """Verify local bytes; a Windows digest must come from outside the receipt."""
    manifest = Path(manifest)
    raw_dir = manifest.parent / "raw"
    if manifest.name != "manifest.json" or manifest.parent.is_symlink() or raw_dir.is_symlink():
        raise ValueError("EVIDENCE_LAYOUT_INVALID")
    return _validate(_read(manifest, MAX_MANIFEST),
                     lambda check, size: _read(raw_dir / check, size),
                     expected_manifest_sha256=expected_manifest_sha256,
                     allow_synthetic=allow_synthetic)


def build(source, retention_reference, records, *, building_windows=False, allow_synthetic=False):
    """Assemble immutable bytes before publishing a receipt; performs no network I/O."""
    blobs, captures = {}, []
    for url, collected_at, method, raw in records:
        check = sha256(raw)
        blobs[check] = raw
        captures.append({"file": f"raw/{check}", "sha256": check, "size_bytes": len(raw), "source_name": source,
                         "collected_at": collected_at, "source_url": url, "capture_method": method})
    raw_manifest = json_bytes({"schema": SCHEMA, "source_name": source,
                               "retention_reference": retention_reference, "captures": captures})
    if len(raw_manifest) > MAX_MANIFEST:
        raise ValueError("EVIDENCE_SIZE_INVALID")
    return _validate(raw_manifest, lambda check, _: blobs[check], building_windows=building_windows,
                     allow_synthetic=allow_synthetic)


def publish(inbox: Path, receipt_id: str, evidence: Evidence, *, populate=None) -> Path:
    """Publish a complete new receipt on one filesystem; never overwrite it."""
    if not isinstance(receipt_id, str) or not RECEIPT_ID.fullmatch(receipt_id):
        raise ValueError("INVALID_RECEIPT_ID")
    source_dir = Path(inbox) / evidence.manifest["source_name"]
    source_dir.mkdir(parents=True, exist_ok=True)
    if source_dir.is_symlink():
        raise ValueError("EVIDENCE_LAYOUT_INVALID")
    destination = source_dir / receipt_id
    if destination.exists() or destination.is_symlink():
        raise ValueError("RECEIPT_ALREADY_EXISTS")
    stage = Path(tempfile.mkdtemp(prefix=".incoming-", dir=source_dir))
    try:
        directory = stage / "evidence"
        (directory / "raw").mkdir(parents=True)
        for check, raw in evidence.blobs.items():
            (directory / "raw" / check).write_bytes(raw)
        (directory / "manifest.json").write_bytes(evidence.manifest_raw)
        if populate:
            populate(stage)
        stage.rename(destination)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return destination / "evidence" / "manifest.json"


def pack_windows(index: Path, inbox: Path, receipt_id: str, *, retention_reference: str) -> Path:
    """Import already captured bytes on Windows; reading the local files is the only input."""
    if os.name != "nt":
        raise ValueError("WINDOWS_LOCAL_ONLY")
    index = Path(index)
    items = load_json(_read(index, MAX_MANIFEST))
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_CAPTURES:
        raise ValueError("CAPTURE_COUNT_INVALID")
    records, total = [], 0
    for item in items:
        if (not isinstance(item, dict) or set(item) != {"file", "source_url", "collected_at"}
                or not isinstance(item["file"], str)
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", item["file"])):
            raise ValueError("WINDOWS_CAPTURE_INDEX_INVALID")
        source_url(WINDOWS, item["source_url"])
        utc(item["collected_at"])
        raw = _read(index.parent / item["file"], MAX_RAW)
        total += len(raw)
        if total > MAX_RECEIPT_BYTES:
            raise ValueError("EVIDENCE_SIZE_INVALID")
        records.append((item["source_url"], item["collected_at"], SPORTTERY_METHOD, raw))
    return publish(inbox, receipt_id, build(WINDOWS, retention_reference, records, building_windows=True))


def accept_windows(manifest: Path, inbox: Path, receipt_id: str, *, expected_manifest_sha256: str) -> Path:
    evidence = verify(manifest, expected_manifest_sha256=expected_manifest_sha256)
    if evidence.manifest["source_name"] != WINDOWS:
        raise ValueError("WINDOWS_EVIDENCE_REQUIRED")
    return publish(inbox, receipt_id, evidence)
