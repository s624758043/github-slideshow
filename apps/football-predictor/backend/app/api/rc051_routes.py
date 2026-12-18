"""Versioned 0.5.1 routes. They do not replace POST /api/predict/{match_id}."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.application.rc051_provenance import (
    REAL_COLLECTION_ENABLED,
    ProvenanceError,
    ProvenanceStore,
)

LOGGER = logging.getLogger("football.rc051.api")


class SourceBody(BaseModel):
    source_id: str
    source_name: str
    endpoint: str
    owner: str
    license_name: str
    license_evidence: str
    license_version: str
    allow_auto_collect: bool = False
    allow_persist: bool = False
    allow_training: bool = False
    allow_commercial: bool = False
    allow_redistribute: bool = False
    dataset_kind: str = "SYNTHETIC_ONLY"


class LicenseBody(BaseModel):
    reviewer: str
    reviewed_at: str
    effective_at: str


class ReviewBody(BaseModel):
    reviewer: str
    reviewed_at: str


class ApproveBody(BaseModel):
    approver: str
    approved_at: str
    owner_approval: bool = False


class SnapshotBody(BaseModel):
    source_id: str
    source_match_id: str
    resource: str
    params: dict = Field(default_factory=dict)
    raw: dict
    captured_at: str
    http_status: int = 200
    headers: dict = Field(default_factory=dict)
    parser_version: str
    parsed: dict
    dataset_kind: str
    timezone_name: str = "UTC"


class FreezeBody(BaseModel):
    dataset_kind: str
    source_id: str
    source_match_id: str
    competition_id: str
    season_id: str
    home_team_id: str
    away_team_id: str
    match_date: str
    prediction_frozen_at: str
    scheduled_kickoff_at: str | None = None
    actual_kickoff_at: str | None = None


class KickoffBody(BaseModel):
    scheduled_kickoff_at: str | None = None
    actual_kickoff_at: str | None = None


class ResultBody(BaseModel):
    dataset_kind: str
    raw: dict
    ft_home: int | None = None
    ft_away: int | None = None
    ht_home: int | None = None
    ht_away: int | None = None
    match_status: str | None = None
    completed_at: str | None = None
    source_published_at: str | None = None
    first_observed_at: str | None = None


class EvidenceBody(BaseModel):
    rows: list[dict] | None = None


def mount_rc051(app: FastAPI, *, enabled: bool, store_path: str | None) -> None:
    store = ProvenanceStore(store_path)
    store.register_unreviewed()
    app.state.rc051_store = store
    app.state.rc051_enabled = enabled

    def disabled():
        return JSONResponse(
            status_code=404,
            content={"prediction_status": "NO_PREDICTION", "reason": "RC051_DISABLED", "probabilities": None},
        )

    @app.get("/api/v051/status")
    def status() -> dict:
        return {
            "model_version": "0.5.1",
            "enabled": enabled,
            "real_collection": REAL_COLLECTION_ENABLED,
            "replaces_044": False,
            "level": "LEVEL_0" if enabled else "DISABLED",
        }

    @app.post("/api/v051/sources")
    def register_source(body: SourceBody):
        if not enabled:
            return disabled()
        try:
            source = store.register_source(**body.model_dump())
        except ProvenanceError as exc:
            return JSONResponse(status_code=409, content={"prediction_status": exc.status, "probabilities": None})
        LOGGER.info("source registered %s", source.source_id)
        return {"source_id": source.source_id, "status": source.status}

    @app.post("/api/v051/sources/{source_id}/license")
    def license_source(source_id: str, body: LicenseBody):
        if not enabled:
            return disabled()
        return _call(lambda: _source_status(store.verify_license(source_id, body.reviewer, body.reviewed_at, body.effective_at)))

    @app.post("/api/v051/sources/{source_id}/time-evidence")
    def time_source(source_id: str, body: ReviewBody):
        if not enabled:
            return disabled()
        return _call(lambda: _source_status(store.verify_time_evidence(source_id, body.reviewer, body.reviewed_at)))

    @app.post("/api/v051/sources/{source_id}/approve")
    def approve_source(source_id: str, body: ApproveBody):
        if not enabled:
            return disabled()
        return _call(
            lambda: _source_status(
                store.approve(source_id, body.approver, body.approved_at, owner_approval=body.owner_approval)
            )
        )

    @app.post("/api/v051/snapshots")
    def capture(body: SnapshotBody):
        if not enabled:
            return disabled()
        return _call(lambda: {"snapshot_id": store.capture(**body.model_dump()).snapshot_id, "appended": True})

    @app.post("/api/v051/freeze")
    async def freeze(request: Request):
        if not enabled:
            return disabled()
        body = FreezeBody.model_validate(await request.json())
        return _call(lambda: _public_freeze(store.freeze(body.model_dump(), prediction_frozen_at=body.prediction_frozen_at, dataset_kind=body.dataset_kind)))

    @app.post("/api/v051/freezes/{match_id}/kickoff")
    def kickoff(match_id: str, body: KickoffBody):
        if not enabled:
            return disabled()
        return _call(lambda: _public_freeze(store.review_kickoff(match_id, scheduled_kickoff_at=body.scheduled_kickoff_at, actual_kickoff_at=body.actual_kickoff_at)))

    @app.post("/api/v051/results/{match_id}")
    def result(match_id: str, body: ResultBody):
        if not enabled:
            return disabled()
        fields = body.model_dump()
        dataset_kind = fields.pop("dataset_kind")
        raw = fields.pop("raw")
        return _call(lambda: store.archive_result(match_id, dataset_kind=dataset_kind, raw=raw, **fields))

    @app.get("/api/v051/freezes/{match_id}")
    def get_freeze(match_id: str):
        if not enabled:
            return disabled()
        record = store.freezes.get(match_id)
        if record is None:
            return JSONResponse(status_code=404, content={"prediction_status": "NO_PREDICTION", "probabilities": None})
        return _public_freeze(record)

    @app.post("/api/v051/freezes/{match_id}/eligibility")
    def eligibility(match_id: str, body: EvidenceBody):
        if not enabled:
            return disabled()
        return store.eligibility(match_id, supplied_rows=body.rows)


def _source_status(source) -> dict:
    return {"source_id": source.source_id, "status": source.status, "real_collection": REAL_COLLECTION_ENABLED}


def _public_freeze(record: dict) -> dict:
    forecast = record["forecast"]
    return {
        "match_id": record["match_id"],
        "model_version": forecast.get("model_version", "0.5.1"),
        "prediction_status": forecast.get("prediction_status"),
        "competition_id": forecast.get("competition_id"),
        "season_id": forecast.get("season_id"),
        "poisson": forecast.get("poisson"),
        "dixon_coles": forecast.get("dixon_coles"),
        "elo": forecast.get("elo"),
        "model_direction": forecast.get("model_direction"),
        "model_probability_gap": forecast.get("model_probability_gap"),
        "input_snapshot_hash": record.get("input_snapshot_hash"),
        "prediction_frozen_at": record.get("prediction_frozen_at"),
        "freeze_valid": record.get("freeze_valid"),
        "invalid_reason": record.get("invalid_reason"),
        "overwrite": False,
        "replaces_044": False,
    }


def _call(func):
    try:
        return func()
    except ProvenanceError as exc:
        LOGGER.info("rc051 refused %s", exc.status)
        return JSONResponse(
            status_code=409,
            content={"prediction_status": exc.status, "reason": exc.detail, "probabilities": None},
        )
