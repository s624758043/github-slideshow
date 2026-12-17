"""Verify trusted receipt + source evidence before normalizing local Phase 2 input."""

import csv
import io
import json
from datetime import datetime, timedelta
from urllib.parse import urlparse

from app.application import rc050_inputs as base
from app.application import rc050_source_evidence as upstream
from app.application.rc050_phase2_storage import SHA, TAG, atomic_bytes, checked_child, load_json, obj_sha, put_json

ROLES = {"fixtures": "fixtures", "history": "results", "results": "results"}
CAPTURE_METHODS = {"official_public_get", "windows_local"}


def _read_pinned(path, sha, *, limit=upstream.MAX_RECEIPT_BYTES):
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise ValueError("PHASE2_INVALID_RECEIPT_HASH")
    with path.open("rb") as file:
        raw = file.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("PHASE2_TRANSFER_FILE_TOO_LARGE")
    if base.digest(raw) != sha:
        raise ValueError(f"PHASE2_RECEIPT_HASH_MISMATCH: {path.name}")
    return raw


def _parse(raw):
    from app.application.rc050_config import _unique_pairs
    return json.loads(raw, object_pairs_hook=_unique_pairs)


def _host(url):
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.username or parsed.password or not parsed.hostname or parsed.port not in (443, None):
        raise ValueError("PHASE2_INVALID_OFFICIAL_URL")
    return parsed.hostname


def _capture_key(item):
    return (item["source_name"], item["source_url"], base.iso(base.clock(item["collected_at"])),
            item["sha256"], item.get("capture_method"))


def _evidence(path, expected, *, source, qualified, mode, now):
    if source in (upstream.JLEAGUE, upstream.WINDOWS):
        verified = upstream.verify(path, expected_manifest_sha256=expected, allow_synthetic=mode == "synthetic")
        raw, manifest, blobs = verified.manifest_raw, verified.manifest, verified.blobs
    else:
        raw = _read_pinned(path, expected, limit=upstream.MAX_MANIFEST)
        manifest, blobs = _parse(raw), {}
    if (manifest["schema"] != "rc050-evidence-v1" or manifest["source_name"] != source
            or not manifest["retention_reference"] or not manifest["captures"]):
        raise ValueError("PHASE2_EVIDENCE_CONTRACT_MISMATCH")
    if mode == "formal" and (manifest.get("mode") == "synthetic" or manifest.get("synthetic") is True):
        raise ValueError("PHASE2_SYNTHETIC_EVIDENCE_NOT_FORMAL")
    hosts = {h for key, row in qualified.items() if key[2] == source for h in row["hosts"]}
    if len(manifest["captures"]) > upstream.MAX_CAPTURES:
        raise ValueError("PHASE2_CAPTURE_COUNT_EXCEEDED")
    captures = {}
    total_size = 0
    observed = set()
    for item in manifest["captures"]:
        sha = item["sha256"]
        if (item["file"] != f"raw/{sha}" or item["source_name"] != source
                or datetime.fromisoformat(item["collected_at"]).utcoffset() != timedelta()
                or base.clock(item["collected_at"]) > now):
            raise ValueError("PHASE2_INVALID_RAW_CAPTURE_REFERENCE")
        method = item["capture_method"]
        if mode == "formal":
            host = _host(item["source_url"])
            if (host not in hosts or method not in CAPTURE_METHODS or
                ((host == "sporttery.cn" or host.endswith(".sporttery.cn"))
                 and method != "windows_local") or
                    (source == "sporttery_windows" and method != "windows_local")):
                raise ValueError("PHASE2_FORMAL_SOURCE_OR_CAPTURE_METHOD_UNQUALIFIED")
        elif method != "synthetic":
            raise ValueError("PHASE2_SMOKE_REQUIRES_EXPLICIT_SYNTHETIC_CAPTURE")
        observation = (item["source_url"], base.clock(item["collected_at"]))
        if observation in observed:
            raise ValueError("PHASE2_CAPTURE_TIME_AMBIGUOUS")
        observed.add(observation)
        content = blobs.get(sha)
        if content is None:
            content = _read_pinned(checked_child(path.parent, "raw", sha), sha, limit=upstream.MAX_RAW)
            blobs[sha] = content
            total_size += len(content)
        if total_size > upstream.MAX_RECEIPT_BYTES:
            raise ValueError("PHASE2_TRANSFER_FILE_TOO_LARGE")
        if type(item["size_bytes"]) is not int or len(content) != item["size_bytes"]:
            raise ValueError("PHASE2_CAPTURE_SIZE_MISMATCH")
        captures[_capture_key(item)] = content
    return raw, captures


def _bundle(path, expected, evidence, *, role, qualified, mode):
    raw = _read_pinned(path, expected, limit=upstream.MAX_MANIFEST)
    bundle = _parse(raw)
    kind = ROLES[role]
    if (bundle["schema"], bundle["mode"], bundle["kind"]) != ("rc050-local-v1", mode, kind):
        raise ValueError("PHASE2_NORMALIZED_CONTRACT_MISMATCH")
    sources = {}
    for item in bundle["artifacts"]:
        key = _capture_key(item)
        sha = item["sha256"]
        # Normalized bundle bytes must be the same response, not a resummarization.
        if key not in evidence or sha in sources:
            raise ValueError("PHASE2_NORMALIZED_ARTIFACT_NOT_LINKED")
        if _read_pinned(checked_child(path.parent, item["file"]), sha, limit=upstream.MAX_RAW) != evidence[key]:
            raise ValueError("PHASE2_NORMALIZED_RAW_MISMATCH")
        sources[sha] = {**item, "collected_at": key[2]}
    table = bundle["table"]
    table_raw = _read_pinned(checked_child(path.parent, table["file"]), table["sha256"])
    reader = csv.DictReader(io.StringIO(table_raw.decode("utf-8-sig"), newline=""))
    fields = {*base.IDENTITY, *base.MATCH_CONTEXT, "source_sha256", "status"}
    if kind == "results":
        fields |= {"available_at", "completed_at", "ft_home", "ft_away", "ht_home", "ht_away"}
    if set(reader.fieldnames or []) != fields or len(reader.fieldnames) != len(fields):
        raise ValueError("PHASE2_NORMALIZED_COLUMNS_INVALID")
    rows, rejected = [], []
    for row in reader:
        try:
            artifact = sources.get(row["source_sha256"])
            config = qualified.get((row["country"], row["league_id"], row["source_name"]))
            if None in row or not artifact or not config:
                raise ValueError("PHASE2_ROW_PROVENANCE_OR_LEAGUE_UNQUALIFIED")
            if mode == "formal" and _host(artifact["source_url"]) not in config["hosts"]:
                raise ValueError("PHASE2_LEAGUE_HOST_MISMATCH")
            item = (base._fixture if kind == "fixtures" else base._result)(row, artifact)
            rows.append({**item, "bundle_sha256": expected})
        except ValueError as exc:
            rejected.append({"line": reader.line_num, "reason": str(exc),
                             "identity": {k: row[k] for k in base.IDENTITY}})
    return raw, table_raw, rows, rejected


def sync_one(root, landing, receipt_path, *, qualified, mode, now):
    """Source bytes enter only from the registered landing + independent trust roots."""
    receipt_raw = receipt_path.read_bytes()
    spec = _parse(receipt_raw)
    source, receipt_id = spec["source_name"], spec["receipt_id"]
    if (spec["schema"] != "rc050-phase2-transfer-v1" or not TAG.fullmatch(source)
            or not TAG.fullmatch(receipt_id) or receipt_path.name != f"{receipt_id}.json"
            or not any(key[2] == source for key in qualified) or set(spec["bundles"]) - set(ROLES)):
        raise ValueError("PHASE2_TRANSFER_RECEIPT_INVALID")
    receipt_sha = base.digest(receipt_raw)
    marker = checked_child(root, "raw_sources", "receipts", f"{receipt_id}.json")
    if marker.is_file():
        if load_json(marker)["receipt_sha256"] != receipt_sha:
            raise ValueError("PHASE2_RECEIPT_ID_ALREADY_USED")
        return "ALREADY_SYNCED"
    pack = checked_child(landing, source, receipt_id)
    evidence_file = checked_child(pack, "evidence", "manifest.json")
    evidence_sha = spec["evidence_manifest_sha256"]
    evidence_raw, evidence = _evidence(evidence_file, evidence_sha, source=source,
                                       qualified=qualified, mode=mode, now=now)
    validated = {}
    for role, sha in spec["bundles"].items():
        path = checked_child(pack, role, "manifest.json")
        validated[role] = (sha, *_bundle(path, sha, evidence, role=role, qualified=qualified, mode=mode))
    for key, raw in evidence.items():
        atomic_bytes(checked_child(root, "raw_sources", "raw", key[3]), raw)
    atomic_bytes(checked_child(root, "raw_sources", "manifests", f"{evidence_sha}.json"), evidence_raw)
    batch_hashes = {}
    for role, (sha, raw, table, rows, rejected) in validated.items():
        folder = "settlements" if role == "results" else "fixtures"
        # The independent receipt marker commits this export. Child files written by
        # a partial attempt are not discoverable as accepted inputs before that marker.
        atomic_bytes(checked_child(root, folder, "bundles", f"{sha}.json"), raw)
        atomic_bytes(checked_child(root, folder, "bundles", f"{sha}.csv"), table)
        batch = {"role": role, "receipt_sha256": receipt_sha, "bundle_sha256": sha,
                 "evidence_sha256": evidence_sha, "rows": rows, "rejected": rejected}
        put_json(checked_child(root, folder, "incoming", role, f"{receipt_id}.json"), batch)
        batch_hashes[role] = obj_sha(batch)
    put_json(marker, {"receipt_id": receipt_id, "receipt_sha256": receipt_sha,
                      "source_name": source, "roles": sorted(validated),
                      "batch_sha256": batch_hashes, "evidence_manifest_sha256": evidence_sha,
                      "synced_at": base.iso(now)})
    return "SYNCED"
