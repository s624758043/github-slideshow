"""Strict, local-only sidecar for the existing CSV import convention.

The production adapter intentionally accepts older exports and mtime/date fallbacks.
The RC sidecar shares the fixture/result field vocabulary, but requires evidence that
the production DTO does not have. It never writes to the production import service.
"""

import csv
import hashlib
import io
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

MODES = {"formal", "synthetic"}
OFFICIAL = {"jleague_data_site": "data.j-league.or.jp", "sporttery_windows": "sporttery.cn"}


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def clock(value):
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("MISSING_OR_INVALID_TIMESTAMP")
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("MISSING_OR_INVALID_TIMESTAMP") from exc
    if stamp.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return stamp.astimezone(timezone.utc)


def iso(stamp):
    return stamp.astimezone(timezone.utc).isoformat(timespec="microseconds")


def day(value):
    return date.fromisoformat(value)


def label(home, away):
    return "H" if home > away else "A" if home < away else "D"


def information_time(result):
    return max(clock(result[name]) for name in ("completed_at", "available_at", "collected_at"))


def version_time(result):
    """Re-capturing older data must not replace a proven newer publication."""
    return clock(result["available_at"])


def _required(row, field):
    value = row.get(field)
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"MISSING_OR_AMBIGUOUS_{field.upper()}")
    return value


IDENTITY = ("country", "league_id", "season_id", "source_name", "source_match_id")
MATCH_CONTEXT = ("home_team_id", "away_team_id", "match_date", "kickoff_at", "match_timezone")


def _common(row, artifact):
    out = {k: _required(row, k) for k in (*IDENTITY, *MATCH_CONTEXT)}
    out["key"] = canonical([out[k] for k in IDENTITY])
    out["kickoff_at"] = iso(clock(out["kickoff_at"]))
    try:
        local_day = clock(out["kickoff_at"]).astimezone(ZoneInfo(out["match_timezone"])).date()
    except KeyError as exc:
        raise ValueError("UNKNOWN_MATCH_TIMEZONE") from exc
    if day(out["match_date"]) != local_day or out["match_date"] != local_day.isoformat():
        raise ValueError("MATCH_DAY_CONFLICT")
    if out["home_team_id"] == out["away_team_id"]:
        raise ValueError("SAME_HOME_AWAY_ID")
    if out["source_name"] != artifact["source_name"]:
        raise ValueError("SOURCE_IDENTITY_CONFLICT")
    if out["source_name"] == "jleague_data_site":
        card_ids = parse_qs(urlparse(artifact["source_url"]).query).get("match_card_id")
        if card_ids is not None and card_ids != [out["source_match_id"]]:
            raise ValueError("JLEAGUE_CARD_ID_CONFLICT")
    out["collected_at"] = artifact["collected_at"]
    out["source_url"] = artifact["source_url"]
    out["source_sha256"] = artifact["sha256"]
    return out


def _score(row, field):
    value = _required(row, field)
    if not re.fullmatch(r"[0-9]{1,3}", value):
        raise ValueError("INVALID_SCORE")
    return int(value)


def _fixture(row, artifact):
    out = _common(row, artifact)
    if row.get("status") != "SCHEDULED":
        raise ValueError("FIXTURE_NOT_SCHEDULED")
    if clock(out["collected_at"]) >= clock(out["kickoff_at"]):
        raise ValueError("FIXTURE_NOT_OBSERVED_PREMATCH")
    return out


def _result(row, artifact):
    out = _common(row, artifact)
    if row.get("status") != "FINAL_90":
        raise ValueError("NOT_FINAL_90")
    end = clock(_required(row, "completed_at"))
    available = clock(_required(row, "available_at"))
    if not clock(out["kickoff_at"]) < end <= available <= clock(out["collected_at"]):
        raise ValueError("RESULT_TIMESTAMP_ORDER")
    out.update(completed_at=iso(end), available_at=iso(available),
               ft_home=_score(row, "ft_home"), ft_away=_score(row, "ft_away"))
    out.update(ht_home=None, ht_away=None, ht_failure_reason=None)
    if not row.get("ht_home") or not row.get("ht_away"):
        out["ht_failure_reason"] = "TARGET_HT_MISSING" if not (
            row.get("ht_home") or row.get("ht_away")
        ) else "TARGET_HT_PARTIAL"
    else:
        try:
            h, a = _score(row, "ht_home"), _score(row, "ht_away")
            if h > out["ft_home"] or a > out["ft_away"]:
                raise ValueError("HT_GT_FT")
            out.update(ht_home=h, ht_away=a)
        except ValueError:
            out["ht_failure_reason"] = "TARGET_HT_INVALID"
    return out


def _verified_file(root, item):
    path = (root / item["file"]).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("FILE_OUTSIDE_BUNDLE")
    raw = path.read_bytes()
    if digest(raw) != item["sha256"]:
        raise ValueError("SHA256_MISMATCH")
    return raw


def read_bundle(manifest: Path, *, mode, kind, now, sources):
    """Checksum both normalized CSV and raw evidence; return accepted rows and rejections.

    Sidecar is a normalized exporter contract, not authentication of an upstream
    signature. The operator must certify each source's timestamps/IDs from raw evidence.
    No URLs are opened. Exact ID fields never fall back to date/team strings.
    """
    manifest = manifest.resolve(strict=True)
    raw = manifest.read_bytes()
    bundle_sha = digest(raw)
    bundle = json.loads(raw)
    if (mode not in MODES or bundle.get("mode") != mode or bundle.get("kind") != kind
            or bundle.get("schema") != "rc050-local-v1" or kind not in {"fixtures", "results"}):
        raise ValueError("BUNDLE_CONTRACT_MISMATCH")
    source_files = {}
    for spec in bundle["artifacts"]:
        checksum = spec["sha256"]
        if checksum in source_files:
            raise ValueError("DUPLICATE_RAW_CHECKSUM")
        _verified_file(manifest.parent, spec)
        collected = clock(spec["collected_at"])
        if collected > now:
            raise ValueError("FUTURE_SOURCE_CAPTURE")
        if mode == "formal":
            host = OFFICIAL.get(spec["source_name"])
            parsed = urlparse(spec["source_url"])
            if (not host or parsed.scheme != "https" or parsed.username or parsed.password
                    or not (parsed.hostname == host or
                            (host == "sporttery.cn" and (parsed.hostname or "").endswith("." + host)))):
                raise ValueError("FORMAL_SOURCE_NOT_APPROVED")
            if host == "sporttery.cn" and spec.get("capture_method") != "windows_local":
                raise ValueError("SPORTTERY_WINDOWS_EVIDENCE_REQUIRED")
        source_files[checksum] = {**spec, "collected_at": iso(collected)}
    table = _verified_file(manifest.parent, bundle["table"])
    reader = csv.DictReader(io.StringIO(table.decode("utf-8-sig"), newline=""))
    cols = reader.fieldnames or []
    expected = {*IDENTITY, *MATCH_CONTEXT, "source_sha256", "status"}
    expected |= ({"available_at", "completed_at", "ft_home", "ft_away", "ht_home", "ht_away"}
                 if kind == "results" else set())
    if set(cols) != expected or len(cols) != len(expected):
        raise ValueError("BUNDLE_COLUMNS_INVALID")
    accepted, rejected = [], []
    for row in reader:
        try:
            if None in row:
                raise ValueError("UNEXPECTED_CSV_VALUE")
            artifact = source_files.get(row["source_sha256"])
            if artifact is None:
                raise ValueError("RAW_ARTIFACT_NOT_LINKED")
            if mode == "formal" and sources.get((row["country"], row["league_id"])) != row["source_name"]:
                raise ValueError("SOURCE_NOT_LOCKED_FOR_LEAGUE")
            value = (_fixture if kind == "fixtures" else _result)(row, artifact)
            accepted.append({**value, "bundle_sha256": bundle_sha})
        except ValueError as exc:
            rejected.append({"line": reader.line_num, "reason": str(exc),
                             "identity": {k: row[k] for k in IDENTITY}})
    return accepted, rejected, bundle_sha


def freeze_history(fixture, versions, cutoff):
    """Latest admissible version per exact ID; no date proxy or source-name matching."""
    latest, ambiguous = {}, set()
    for row in versions:
        if row["country"] != fixture["country"] or row["league_id"] != fixture["league_id"]:
            continue
        if row["key"] == fixture["key"] or information_time(row) >= cutoff:
            continue
        if row["source_name"] != fixture["source_name"]:
            continue
        key = row["key"]
        old = latest.get(key)
        if old is None or version_time(old) < version_time(row):
            latest[key] = row
            ambiguous.discard(key)
        elif version_time(old) == version_time(row):
            compared = (*MATCH_CONTEXT, "ft_home", "ft_away", "ht_home", "ht_away",
                        "completed_at", "available_at")
            if any(row[k] != old[k] for k in compared):
                ambiguous.add(key)
            elif canonical(row) < canonical(old):
                latest[key] = row
    return sorted((v for k, v in latest.items() if k not in ambiguous),
                  key=lambda r: (information_time(r), r["key"])), sorted(ambiguous)
