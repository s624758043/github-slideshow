"""FastAPI routes for M1 data management."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.csv_excel import CsvExcelAdapter
from app.adapters.dtos import DataTier, FetchWindow
from app.application.backtest import RunBacktest
from app.application.completeness import AssessCompleteness
from app.application.evaluate_value import EvaluateValue
from app.application.import_service import ImportService
from app.application.parlay_service import ParlayService
from app.application.predict import PredictMatch
from app.application.quality import DataQualityService
from app.application.staking_service import StakingService
from app.application.value_gate import try_emit_analysis_conclusion
from app.domain.value import MARKET_MIXED
from app.gateways.sandbox import forced_tier_for_path, is_sandbox_path
from app.infrastructure.db import get_engine, get_session_factory, init_db
from app.infrastructure import models as m
from sqlalchemy import select


class ImportRequest(BaseModel):
    path: str = Field(..., description="Directory containing CSV/XLSX files")
    sandbox: bool = False


class EmitConclusionRequest(BaseModel):
    match_id: int
    market_type: str = "jc_sp"
    play_type: str = "1x2"
    selection_key: str = "H"
    reason_json: Optional[str] = None
    sandbox: bool = False


class PredictRequest(BaseModel):
    sandbox: bool = False
    model_version: Optional[str] = None


class ValueRequest(BaseModel):
    market_type: str = "jc_sp"
    play_type: str = "1x2"
    sandbox: bool = False
    min_ev: float = 0.0


class ParlayRequest(BaseModel):
    match_ids: list[int]
    market_type: str = "jc_sp"
    parlay_types: list[str] = Field(default_factory=lambda: ["2x1", "3x1", "6x1"])
    min_ev: float = 0.0


class StakingRequest(BaseModel):
    opportunities: list[dict]
    bankroll: float
    reserve: float = 0.0
    max_stake_pct: float = 0.05
    kelly_fraction_q: float = 0.25
    max_per_match: Optional[float] = None
    max_per_day: Optional[float] = None
    fixed_stake: Optional[float] = None


class BacktestRequest(BaseModel):
    match_ids: Optional[list[int]] = None
    model_version: Optional[str] = None
    require_official_for_calibration: bool = False
    market_type_for_roi: str = "jc_sp"


def create_app(
    *,
    database_url: str = "sqlite:///./football_predictor_m1.db",
    session_factory: Optional[sessionmaker] = None,
) -> FastAPI:
    if session_factory is None:
        engine = get_engine(database_url)
        init_db(engine)
        session_factory = get_session_factory(engine)

    app = FastAPI(
        title="Football Predictor M1–M3",
        description="量化分析平台 — 数据 + 预测 + EV/串关/资金/回测（非荐单软件；无完整前端）",
        version="0.3.0",
    )
    app.state.session_factory = session_factory

    def get_db() -> Session:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "milestone": "M3"}

    @app.post("/api/value/{match_id}")
    def evaluate_value(match_id: int, body: ValueRequest, db: Session = Depends(get_db)) -> dict:
        try:
            out = EvaluateValue(db).evaluate(
                match_id,
                market_type=body.market_type,
                play_type=body.play_type,
                sandbox=body.sandbox,
                min_ev=body.min_ev,
            )
        except ValueError as exc:
            code = MARKET_MIXED if str(exc) == MARKET_MIXED else "BAD_REQUEST"
            raise HTTPException(status_code=400, detail={"code": code, "message": str(exc)}) from exc
        return out.as_dict()

    @app.post("/api/parlays/generate")
    def parlays_generate(body: ParlayRequest, db: Session = Depends(get_db)) -> dict:
        return ParlayService(db).generate_from_matches(
            body.match_ids,
            market_type=body.market_type,
            parlay_types=tuple(body.parlay_types),  # type: ignore[arg-type]
            min_ev=body.min_ev,
        ).as_dict()

    @app.post("/api/staking/allocate")
    def staking_allocate(body: StakingRequest, db: Session = Depends(get_db)) -> dict:
        try:
            return StakingService(db).allocate(
                body.opportunities,
                bankroll=body.bankroll,
                reserve=body.reserve,
                max_stake_pct=body.max_stake_pct,
                kelly_fraction_q=body.kelly_fraction_q,
                max_per_match=body.max_per_match,
                max_per_day=body.max_per_day,
                fixed_stake=body.fixed_stake,
            ).as_dict()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": "BAD_REQUEST", "message": str(exc)}) from exc

    @app.post("/api/backtests")
    def run_backtest(body: BacktestRequest, db: Session = Depends(get_db)) -> dict:
        runner = RunBacktest(
            db, model_version=body.model_version or "poisson-dc-0.2.0"
        )
        try:
            out = runner.run(
                match_ids=body.match_ids,
                require_official_for_calibration=body.require_official_for_calibration,
                market_type_for_roi=body.market_type_for_roi,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": "BACKTEST_ERROR", "message": str(exc)}) from exc
        return out.as_dict()

    @app.post("/api/predict/{match_id}")
    def predict_match(
        match_id: int, body: PredictRequest | None = None, db: Session = Depends(get_db)
    ) -> dict:
        body = body or PredictRequest()
        try:
            if body.model_version:
                out = PredictMatch(db, model_version=body.model_version).predict(
                    match_id, sandbox=body.sandbox
                )
            else:
                out = PredictMatch(db).predict(match_id, sandbox=body.sandbox)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return out.as_dict()

    @app.get("/api/model-versions")
    def model_versions(db: Session = Depends(get_db)) -> list[dict]:
        rows = db.scalars(select(m.ModelVersion).order_by(m.ModelVersion.created_at)).all()
        return [
            {
                "version_tag": r.version_tag,
                "algo": r.algo,
                "param_json": r.param_json,
                "created_at": r.created_at,
            }
            for r in rows
        ]

    @app.post("/api/import/bundle")
    def import_bundle(body: ImportRequest, db: Session = Depends(get_db)) -> dict:
        path = Path(body.path)
        if not path.is_dir():
            raise HTTPException(status_code=400, detail="path is not a directory")
        sandbox = body.sandbox or is_sandbox_path(path)
        force_tier = DataTier.SIMULATED if sandbox else forced_tier_for_path(path)
        adapter = CsvExcelAdapter(path, force_tier=force_tier)
        result = ImportService(db).import_bundle(
            adapter, FetchWindow(), source_path=str(path)
        )
        return {
            "adapter": adapter.name,
            "sandbox": sandbox,
            "force_tier": force_tier.value,
            "result": result.__dict__,
            "adapter_health": adapter.health().__dict__,
        }

    @app.get("/api/matches")
    def list_matches(
        db: Session = Depends(get_db),
        include_simulated: bool = Query(False),
    ) -> list[dict]:
        q = select(m.Match)
        if not include_simulated:
            q = q.where(m.Match.data_tier != DataTier.SIMULATED.value)
        rows = db.scalars(q.order_by(m.Match.kickoff_at)).all()
        return [
            {
                "id": r.id,
                "external_match_key": r.external_match_key,
                "jc_match_no": r.jc_match_no,
                "kickoff_at": r.kickoff_at,
                "data_tier": r.data_tier,
                "data_status": r.data_status,
                "source_name": r.source_name,
                "collected_at": r.collected_at,
            }
            for r in rows
        ]

    @app.get("/api/matches/{match_id}/completeness")
    def match_completeness(match_id: int, db: Session = Depends(get_db)) -> dict:
        report = AssessCompleteness(db).assess(match_id)
        return report.as_dict()

    @app.post("/api/analysis/conclusions")
    def emit_conclusion(body: EmitConclusionRequest, db: Session = Depends(get_db)) -> dict:
        row, gate = try_emit_analysis_conclusion(
            db,
            match_id=body.match_id,
            market_type=body.market_type,
            play_type=body.play_type,
            selection_key=body.selection_key,
            reason_json=body.reason_json,
            sandbox=body.sandbox,
        )
        if not gate.allowed:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": gate.code,
                    "message": gate.message,
                    "completeness": gate.completeness.as_dict(),
                },
            )
        return {
            "id": row.id if row else None,
            "code": None,
            "message": "analysis conclusion recorded",
            "completeness": gate.completeness.as_dict(),
        }

    @app.get("/api/data-quality")
    def data_quality(db: Session = Depends(get_db)) -> dict:
        return DataQualityService(db).summarize().as_dict()

    return app
