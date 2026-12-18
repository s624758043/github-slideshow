"""Append-only evidence for 0.5.1.

Real collection is closed. A source becomes SOURCE_APPROVED only after license
review, time-evidence review and an explicit owner approval. Approval still
does not open real collection.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

SYNTHETIC_ONLY = "SYNTHETIC_ONLY"
REAL_COLLECTION_ENABLED = False
LOGGER = logging.getLogger("football.rc051")

SOURCE_PENDING = "SOURCE_PENDING"
SOURCE_LICENSE_VERIFIED = "SOURCE_LICENSE_VERIFIED"
SOURCE_TIME_EVIDENCE_VERIFIED = "SOURCE_TIME_EVIDENCE_VERIFIED"
SOURCE_APPROVED = "SOURCE_APPROVED"
SOURCE_REJECTED = "SOURCE_REJECTED"

UNREVIEWED_SOURCES = (
    "jingcai",
    "uefa",
    "openfootball",
    "openligadb",
    "open-matchday",
    "jleague",
)


class ProvenanceError(ValueError):
    def __init__(self, status: str, detail: str = ""):
        super().__init__(status if not detail else f"{status}:{detail}")
        self.status = status
        self.detail = detail


def parse_utc(value: str | None, *, field_name: str) -> datetime:
    if not isinstance(value, str) or value == "":
        raise ProvenanceError("MISSING_TIME", field_name)
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ProvenanceError("BAD_TIME", field_name) from exc
    if parsed.tzinfo is None:
        raise ProvenanceError("NAIVE_TIME", field_name)
    return parsed.astimezone(timezone.utc)


def canonical_bytes(payload) -> bytes:
    if isinstance(payload, bytes):
        return payload
    if isinstance(payload, str):
        return payload.encode()
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def assert_synthetic(dataset_kind: str) -> None:
    if REAL_COLLECTION_ENABLED or dataset_kind != SYNTHETIC_ONLY:
        raise ProvenanceError("REAL_COLLECTION_CLOSED", dataset_kind)


def classify_evidence(rows: list[dict]) -> str:
    """Date-only rows stay research evidence. They are never a strict sample."""
    if rows and all(
        row.get("match_date") and not row.get("completed_at") and not row.get("first_observed_at")
        for row in rows
    ):
        return "DATE_ONLY_RESEARCH"
    return "STRICT_INELIGIBLE" if not rows else "CLOCKED"


@dataclass
class Source:
    source_id: str
    source_name: str
    endpoint: str
    owner: str
    license_name: str
    license_evidence: str
    license_version: str
    allow_auto_collect: bool
    allow_persist: bool
    allow_training: bool
    allow_commercial: bool
    allow_redistribute: bool
    reviewer: str | None = None
    reviewed_at: str | None = None
    effective_at: str | None = None
    status: str = SOURCE_PENDING
    license_checked: bool = False
    time_checked: bool = False
    approver: str | None = None
    approved_at: str | None = None
    dataset_kind: str = SYNTHETIC_ONLY


@dataclass
class Snapshot:
    snapshot_id: str
    source_id: str
    source_match_id: str
    resource: str
    params: dict
    raw: bytes
    captured_at: str
    first_observed_at: str
    http_status: int
    headers: dict
    raw_sha256: str
    timezone_name: str
    parser_version: str
    parsed: dict
    dataset_kind: str


class ProvenanceStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.sources: dict[str, Source] = {}
        self.snapshots: list[Snapshot] = []
        self.freezes: dict[str, dict] = {}
        self.results: dict[str, list[dict]] = {}
        self.gaps: list[dict] = []
        self._seq = 0
        if self.path and self.path.exists():
            self.import_bytes(self.path.read_bytes())

    def register_source(self, **kwargs) -> Source:
        if kwargs.get("status") == SOURCE_APPROVED:
            raise ProvenanceError("SOURCE_NOT_APPROVED", "approval is a separate step")
        kwargs["status"] = SOURCE_PENDING
        if kwargs["source_id"] in self.sources:
            raise ProvenanceError("SOURCE_EXISTS", kwargs["source_id"])
        source = Source(**kwargs)
        self.sources[source.source_id] = source
        self._persist()
        return source

    def register_unreviewed(self) -> list[str]:
        for name in UNREVIEWED_SOURCES:
            if name not in self.sources:
                self.register_source(
                    source_id=name,
                    source_name=name,
                    endpoint="",
                    owner="unreviewed",
                    license_name="unreviewed",
                    license_evidence="",
                    license_version="",
                    allow_auto_collect=False,
                    allow_persist=False,
                    allow_training=False,
                    allow_commercial=False,
                    allow_redistribute=False,
                )
        return [self.sources[name].status for name in UNREVIEWED_SOURCES]

    def verify_license(self, source_id: str, reviewer: str, reviewed_at: str, effective_at: str) -> Source:
        source = self._source(source_id)
        if source.status == SOURCE_REJECTED:
            raise ProvenanceError("SOURCE_REJECTED")
        required = (
            source.endpoint,
            source.owner,
            source.license_name,
            source.license_evidence,
            source.license_version,
            reviewer,
            reviewed_at,
            effective_at,
        )
        if any(item in (None, "") for item in required):
            raise ProvenanceError("LICENSE_EVIDENCE_INCOMPLETE")
        parse_utc(reviewed_at, field_name="reviewed_at")
        parse_utc(effective_at, field_name="effective_at")
        source.license_checked = True
        source.reviewer = reviewer
        source.reviewed_at = reviewed_at
        source.effective_at = effective_at
        if source.status == SOURCE_PENDING:
            source.status = SOURCE_LICENSE_VERIFIED
        self._persist()
        return source

    def verify_time_evidence(self, source_id: str, reviewer: str, reviewed_at: str) -> Source:
        source = self._source(source_id)
        if not source.license_checked:
            raise ProvenanceError("LICENSE_REQUIRED_FIRST")
        parse_utc(reviewed_at, field_name="reviewed_at")
        source.time_checked = True
        source.status = SOURCE_TIME_EVIDENCE_VERIFIED
        source.reviewer = reviewer
        source.reviewed_at = reviewed_at
        self._persist()
        return source

    def approve(self, source_id: str, approver: str, approved_at: str, *, owner_approval: bool) -> Source:
        source = self._source(source_id)
        if not owner_approval or not approver:
            raise ProvenanceError("OWNER_APPROVAL_REQUIRED")
        if not (source.license_checked and source.time_checked and source.status == SOURCE_TIME_EVIDENCE_VERIFIED):
            raise ProvenanceError("SOURCE_NOT_APPROVED", "license and time evidence are both required")
        parse_utc(approved_at, field_name="approved_at")
        source.status = SOURCE_APPROVED
        source.approver = approver
        source.approved_at = approved_at
        self._persist()
        return source

    def reject(self, source_id: str, reviewer: str, reviewed_at: str) -> Source:
        source = self._source(source_id)
        parse_utc(reviewed_at, field_name="reviewed_at")
        source.status = SOURCE_REJECTED
        source.reviewer = reviewer
        source.reviewed_at = reviewed_at
        self._persist()
        return source

    def capture(
        self,
        *,
        source_id: str,
        source_match_id: str,
        resource: str,
        params: dict,
        raw,
        captured_at: str,
        http_status: int,
        headers: dict,
        parser_version: str,
        parsed: dict,
        dataset_kind: str,
        timezone_name: str = "UTC",
    ) -> Snapshot:
        assert_synthetic(dataset_kind)
        source = self._source(source_id)
        if source.status != SOURCE_APPROVED:
            raise ProvenanceError("SOURCE_NOT_APPROVED")
        if not source.allow_auto_collect:
            raise ProvenanceError("COLLECT_NOT_LICENSED")
        if not source.allow_persist:
            raise ProvenanceError("PERSIST_NOT_LICENSED")
        parse_utc(captured_at, field_name="captured_at")
        body = canonical_bytes(raw)
        digest = sha256_hex(body)
        for existing in self.snapshots:
            if (
                existing.source_id == source_id
                and existing.source_match_id == source_match_id
                and existing.raw_sha256 == digest
            ):
                return existing
        first_observed = captured_at
        result_key = _result_key(parsed)
        for existing in self.snapshots:
            if existing.source_id == source_id and existing.source_match_id == source_match_id:
                if _result_key(existing.parsed) == result_key:
                    if parse_utc(existing.first_observed_at, field_name="first_observed_at") <= parse_utc(
                        captured_at, field_name="captured_at"
                    ):
                        first_observed = existing.first_observed_at
        self._seq += 1
        snapshot = Snapshot(
            snapshot_id=f"snap-{self._seq}",
            source_id=source_id,
            source_match_id=source_match_id,
            resource=resource,
            params=dict(params),
            raw=body,
            captured_at=captured_at,
            first_observed_at=first_observed,
            http_status=http_status,
            headers=dict(headers),
            raw_sha256=digest,
            timezone_name=timezone_name,
            parser_version=parser_version,
            parsed=deepcopy(parsed),
            dataset_kind=dataset_kind,
        )
        self.snapshots.append(snapshot)
        for field_name in ("completed_at", "ht_home", "ht_away", "source_published_at"):
            if snapshot.parsed.get(field_name) in (None, ""):
                self.gaps.append(
                    {
                        "snapshot_id": snapshot.snapshot_id,
                        "source_match_id": source_match_id,
                        "field": field_name,
                    }
                )
        self._persist()
        return snapshot

    def read_snapshot(self, snapshot_id: str) -> Snapshot:
        snapshot = next(item for item in self.snapshots if item.snapshot_id == snapshot_id)
        if sha256_hex(snapshot.raw) != snapshot.raw_sha256:
            raise ProvenanceError("SNAPSHOT_HASH_MISMATCH", snapshot_id)
        return snapshot

    def freeze(self, fixture: dict, *, prediction_frozen_at: str, dataset_kind: str) -> dict:
        assert_synthetic(dataset_kind)
        from app.application.rc051_forecast import admit_history, forecast_match

        match_id = fixture["source_match_id"]
        if match_id in self.freezes:
            stored = deepcopy(self.freezes[match_id])
            stored["overwrite"] = False
            LOGGER.info("freeze kept %s", match_id)
            return stored
        source = self._source(fixture["source_id"])
        frozen_at = parse_utc(prediction_frozen_at, field_name="prediction_frozen_at")
        kick_text, kick_basis = _kickoff(fixture)
        kick = parse_utc(kick_text, field_name=kick_basis)
        if frozen_at >= kick:
            raise ProvenanceError("FREEZE_NOT_BEFORE_KICKOFF")
        if source.status != SOURCE_APPROVED:
            return _empty_freeze(fixture, prediction_frozen_at, kick_text, kick_basis, "SOURCE_NOT_APPROVED")

        admitted_ids = []
        history = []
        for snapshot in self.snapshots:
            if snapshot.source_id != source.source_id or snapshot.source_match_id == match_id:
                continue
            try:
                self.read_snapshot(snapshot.snapshot_id)
            except ProvenanceError:
                continue
            parsed = snapshot.parsed
            if parsed.get("ft_home") in (None, "") or parsed.get("ft_away") in (None, ""):
                continue
            if not parsed.get("completed_at"):
                continue
            observed = parse_utc(snapshot.first_observed_at, field_name="first_observed_at")
            completed = parse_utc(parsed["completed_at"], field_name="completed_at")
            if observed >= kick or completed >= kick:
                continue
            if parsed.get("match_date", "") >= fixture["match_date"]:
                continue
            row = dict(parsed)
            row["source_name"] = source.source_name
            row["available_at"] = snapshot.first_observed_at
            history.append(row)
            admitted_ids.append(snapshot.snapshot_id)

        forecast_fixture = {
            "source_name": source.source_name,
            "competition_id": fixture["competition_id"],
            "season_id": fixture["season_id"],
            "source_match_id": match_id,
            "home_team_id": fixture["home_team_id"],
            "away_team_id": fixture["away_team_id"],
            "match_date": fixture["match_date"],
            "kickoff_at": kick_text,
        }
        window, _coverage = admit_history(forecast_fixture, history)
        digest = sha256_hex(canonical_bytes(_hash_payload(forecast_fixture, window)))
        forecast = forecast_match(forecast_fixture, history)
        forecast["input_snapshot_hash"] = digest
        forecast["prediction_frozen_at"] = prediction_frozen_at
        record = {
            "match_id": match_id,
            "source_id": source.source_id,
            "dataset_kind": SYNTHETIC_ONLY,
            "prediction_frozen_at": prediction_frozen_at,
            "kickoff_at": kick_text,
            "kickoff_basis": kick_basis,
            "freeze_valid": True,
            "invalid_reason": None,
            "input_snapshot_hash": digest,
            "admitted_snapshot_ids": admitted_ids,
            "forecast": forecast,
            "overwrite": False,
        }
        self.freezes[match_id] = record
        LOGGER.info("freeze created %s %s", match_id, forecast["prediction_status"])
        self._persist()
        return deepcopy(record)

    def review_kickoff(self, match_id: str, *, scheduled_kickoff_at: str | None, actual_kickoff_at: str | None) -> dict:
        record = self.freezes[match_id]
        before = deepcopy(record["forecast"])
        kick_text = actual_kickoff_at or scheduled_kickoff_at
        basis = "actual_kickoff_at" if actual_kickoff_at else "scheduled_kickoff_at"
        kick = parse_utc(kick_text, field_name=basis)
        frozen = parse_utc(record["prediction_frozen_at"], field_name="prediction_frozen_at")
        record["kickoff_at"] = kick_text
        record["kickoff_basis"] = basis
        if frozen >= kick:
            record["freeze_valid"] = False
            record["invalid_reason"] = "FREEZE_NOT_BEFORE_KICKOFF"
        record["forecast"] = before
        self._persist()
        return deepcopy(record)

    def archive_result(self, match_id: str, *, dataset_kind: str, raw, **fields) -> dict:
        assert_synthetic(dataset_kind)
        if match_id not in self.freezes:
            raise ProvenanceError("NO_FREEZE")
        if fields.get("completed_at"):
            parse_utc(fields["completed_at"], field_name="completed_at")
        if fields.get("first_observed_at"):
            parse_utc(fields["first_observed_at"], field_name="first_observed_at")
        if fields.get("source_published_at"):
            parse_utc(fields["source_published_at"], field_name="source_published_at")
        body = canonical_bytes(raw)
        versions = self.results.setdefault(match_id, [])
        record = {
            "version": len(versions) + 1,
            "ft_home": fields.get("ft_home"),
            "ft_away": fields.get("ft_away"),
            "ht_home": fields.get("ht_home"),
            "ht_away": fields.get("ht_away"),
            "match_status": fields.get("match_status"),
            "completed_at": fields.get("completed_at"),
            "source_published_at": fields.get("source_published_at"),
            "first_observed_at": fields.get("first_observed_at"),
            "raw_sha256": sha256_hex(body),
            "dataset_kind": SYNTHETIC_ONLY,
        }
        versions.append(record)
        self._persist()
        return deepcopy(record)

    def eligibility(self, match_id: str, *, supplied_rows: list[dict] | None = None) -> dict:
        if supplied_rows is not None and classify_evidence(supplied_rows) == "DATE_ONLY_RESEARCH":
            return {"mode": "DATE_ONLY_RESEARCH", "reasons": ["DATE_ONLY"], "strict": False}
        record = self.freezes.get(match_id)
        if record is None:
            return {"mode": "STRICT_INELIGIBLE", "reasons": ["NO_FREEZE"], "strict": False}
        reasons = []
        kick = None
        source = self.sources.get(record["source_id"])
        if source is None or source.status != SOURCE_APPROVED or not source.license_checked:
            reasons.append("SOURCE_NOT_APPROVED")
        if not record.get("freeze_valid"):
            reasons.append(record.get("invalid_reason") or "FREEZE_INVALID")
        try:
            kick = parse_utc(record["kickoff_at"], field_name=record["kickoff_basis"])
            frozen = parse_utc(record["prediction_frozen_at"], field_name="prediction_frozen_at")
            if record["kickoff_basis"] != "actual_kickoff_at":
                reasons.append("ACTUAL_KICKOFF_MISSING")
            elif frozen >= kick:
                reasons.append("FREEZE_NOT_BEFORE_KICKOFF")
        except ProvenanceError as exc:
            reasons.append(exc.status)
        admitted = []
        for snapshot_id in record["admitted_snapshot_ids"]:
            try:
                snapshot = self.read_snapshot(snapshot_id)
            except ProvenanceError:
                reasons.append("SNAPSHOT_HASH_MISMATCH")
                continue
            if snapshot.source_id != record["source_id"]:
                reasons.append("IDENTITY_NAMESPACE")
            if kick is not None:
                observed = parse_utc(snapshot.first_observed_at, field_name="first_observed_at")
                if observed >= kick:
                    reasons.append("OBSERVED_AFTER_KICKOFF")
            if snapshot.parsed.get("source_match_id") == match_id:
                reasons.append("TARGET_RESULT_IN_INPUT")
            admitted.append(snapshot)
        if not admitted:
            reasons.append("HISTORY_INCOMPLETE")
        forecast = record["forecast"]
        if forecast.get("input_snapshot_hash") != record["input_snapshot_hash"]:
            reasons.append("INPUT_HASH")
        unique = list(dict.fromkeys(reasons))
        mode = "STRICT" if not unique else "STRICT_INELIGIBLE"
        return {"mode": mode, "reasons": unique, "strict": mode == "STRICT"}

    def export_bytes(self) -> bytes:
        payload = {
            "seq": self._seq,
            "sources": [asdict(source) for source in self.sources.values()],
            "snapshots": [_snapshot_dict(snapshot) for snapshot in self.snapshots],
            "freezes": self.freezes,
            "results": self.results,
            "gaps": self.gaps,
        }
        return canonical_bytes(payload)

    def import_bytes(self, blob: bytes) -> None:
        payload = json.loads(blob.decode())
        snapshots = []
        for item in payload["snapshots"]:
            if item["dataset_kind"] != SYNTHETIC_ONLY:
                raise ProvenanceError("REAL_COLLECTION_CLOSED")
            raw = base64.b64decode(item["raw_b64"])
            item = dict(item)
            item["raw"] = raw
            del item["raw_b64"]
            snapshots.append(Snapshot(**item))
        self._seq = payload["seq"]
        self.sources = {item["source_id"]: Source(**item) for item in payload["sources"]}
        self.snapshots = snapshots
        self.freezes = payload["freezes"]
        self.results = payload["results"]
        self.gaps = payload["gaps"]

    def _source(self, source_id: str) -> Source:
        try:
            return self.sources[source_id]
        except KeyError as exc:
            raise ProvenanceError("SOURCE_NOT_APPROVED", source_id) from exc

    def _persist(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_bytes(self.export_bytes())
        temporary.replace(self.path)


def _result_key(parsed: dict) -> str:
    return json.dumps(
        {
            "ft_home": parsed.get("ft_home"),
            "ft_away": parsed.get("ft_away"),
            "match_status": parsed.get("match_status"),
        },
        sort_keys=True,
    )


def _kickoff(fixture: dict) -> tuple[str, str]:
    if fixture.get("actual_kickoff_at"):
        return fixture["actual_kickoff_at"], "actual_kickoff_at"
    if fixture.get("scheduled_kickoff_at"):
        return fixture["scheduled_kickoff_at"], "scheduled_kickoff_at"
    raise ProvenanceError("MISSING_TIME", "kickoff")


def _hash_payload(fixture: dict, rows: list[dict]) -> dict:
    return {
        "fixture": {
            "source_match_id": fixture["source_match_id"],
            "competition_id": fixture["competition_id"],
            "season_id": fixture["season_id"],
            "home_team_id": fixture["home_team_id"],
            "away_team_id": fixture["away_team_id"],
            "match_date": fixture["match_date"],
            "kickoff_at": fixture.get("kickoff_at"),
        },
        "history": [
            {
                "source_match_id": row["source_match_id"],
                "ft_home": row["ft_home"],
                "ft_away": row["ft_away"],
                "available_at": row["available_at"],
                "completed_at": row["completed_at"],
            }
            for row in sorted(rows, key=lambda item: item["source_match_id"])
        ],
    }


def _empty_freeze(fixture: dict, frozen_at: str, kick: str, basis: str, status: str) -> dict:
    return {
        "match_id": fixture["source_match_id"],
        "source_id": fixture["source_id"],
        "dataset_kind": SYNTHETIC_ONLY,
        "prediction_frozen_at": frozen_at,
        "kickoff_at": kick,
        "kickoff_basis": basis,
        "freeze_valid": False,
        "invalid_reason": status,
        "input_snapshot_hash": None,
        "admitted_snapshot_ids": [],
        "forecast": {
            "model_version": "0.5.1",
            "prediction_status": status,
            "match_id": fixture["source_match_id"],
            "competition_id": fixture["competition_id"],
            "season_id": fixture["season_id"],
            "poisson": {"probabilities": None, "one_x_two": None, "reason": status},
            "dixon_coles": {"probabilities": None, "one_x_two": None, "reason": status},
            "elo": {"baseline": None, "experiments": {}, "reason": status},
            "model_direction": {},
            "model_probability_gap": None,
            "input_snapshot_hash": None,
            "prediction_frozen_at": frozen_at,
        },
        "overwrite": False,
    }


def _snapshot_dict(snapshot: Snapshot) -> dict:
    payload = asdict(snapshot)
    payload["raw_b64"] = base64.b64encode(payload.pop("raw")).decode()
    return payload
