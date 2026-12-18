"""FastAPI routes for M1 data management."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from app.api.identity_gate import path_inside_data, relative_data_path, require_viewer
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.csv_excel import CsvExcelAdapter
from app.adapters.dtos import DataTier, FetchWindow
from app.application.backtest import RunBacktest
from app.application.completeness import AssessCompleteness
from app.application.evaluate_value import EvaluateValue
from app.application.evaluate_value import PLAY_TYPES
from app.application.export_report import build_analysis_workbook
from app.application.freeze import FreezeError, freeze_prediction, list_freezes
from app.application.mixed_parlay import LegInput, MixedParlayService
from app.application.import_service import ImportService
from app.application.match_views import list_matches_enriched, match_detail
from app.application.parlay_service import ParlayService
from app.application.predict import DEFAULT_MODEL_VERSION, PredictMatch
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


class NamedImportRequest(BaseModel):
    name: str = Field(..., description="Folder under data/imports/{tier}/, e.g. jc_261205")
    tier: str = Field("live", description="live or sandbox")


class SpPackImportRequest(BaseModel):
    bundle_name: str = Field("jc_261205", description="Verified live bundle folder name")
    tier: str = Field("live", description="live or sandbox")
    ocr_dir: Optional[str] = Field(
        None,
        description="Optional absolute/relative dir of ocr_*.json; default <bundle>/source/sp_import",
    )
    dry_run: bool = False
    then_import_bundle: bool = Field(
        True, description="After merging odds CSV, run CSV import into DB"
    )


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
    research_mode: bool = Field(
        False,
        description="True: allow RESEARCH_ONLY matches; only 1x2/handicap with existing SP; no formal persist",
    )


class TodayPlansRequest(BaseModel):
    match_ids: Optional[list[int]] = Field(
        None, description="Defaults to all JC matches in DB"
    )
    include_kicked_off: bool = False
    parlay_types: list[str] = Field(default_factory=lambda: ["2x1", "3x1", "6x1"])
    research_min_ev: float = Field(
        -1.0, description="EV floor for research SP parlays (not formal)"
    )
    slate_name: Optional[str] = Field(
        None, description="Load data/imports/live/{slate_name}/model_slate.json"
    )
    model_slate: Optional[dict] = Field(
        None, description="Inline published model snapshot; odds inside are reference only"
    )


class MixedLeg(BaseModel):
    match_id: int
    play_type: str
    selection_key: str
    odds_decimal: Optional[float] = None


class MixedParlayRequest(BaseModel):
    legs: list[MixedLeg]
    sizes: list[int] = Field(default_factory=lambda: [2])
    stake_per_ticket: float = 2.0
    multiplier: int = 1


class FreezeRequest(BaseModel):
    role: str = "primary"
    note: Optional[str] = None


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
    rc051_enabled: bool | None = None,
    rc051_store_path: str | None = None,
) -> FastAPI:
    if session_factory is None:
        engine = get_engine(database_url)
        init_db(engine)
        session_factory = get_session_factory(engine)

    app = FastAPI(
        title="Football Predictor M1–M6",
        description="量化分析平台 — 数据 + 预测 + 价值分析 + Web UI（非荐单软件）",
        version="0.6.0",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:8000", "http://127.0.0.1:5173"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["content-type"],
    )

    @app.middleware("http")
    async def viewer_gate(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api") and path != "/api/health" and request.method != "OPTIONS":
            try:
                require_viewer(request)
            except HTTPException as exc:
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        response = await call_next(request)
        if path.startswith("/api"):
            response.headers["cache-control"] = "private, no-store"
        return response
    app.state.session_factory = session_factory

    def get_db() -> Session:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    @app.get("/api/health")
    def health() -> dict:
        return {
            "status": "ok",
            "milestone": "UI",
            "model_version": DEFAULT_MODEL_VERSION,
        }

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
            research_mode=body.research_mode,
        ).as_dict()

    @app.post("/api/plans/today")
    def plans_today(body: TodayPlansRequest | None = None, db: Session = Depends(get_db)) -> dict:
        """一键今日研究方案：单场众数 + research EV 串 + 最大概率组合（含缺 SP 标记）。"""
        from app.application.model_max_plan import SlateError, load_model_slate
        from app.application.today_plans import TodayPlansService

        body = body or TodayPlansRequest()
        slate = body.model_slate
        if slate is None and body.slate_name:
            try:
                slate = load_model_slate(_imports_root().parent.parent, body.slate_name)
            except SlateError as exc:
                status = 404 if exc.code == "SLATE_NOT_FOUND" else 400
                raise HTTPException(
                    status_code=status, detail={"code": exc.code, "message": str(exc)}
                ) from exc
        return TodayPlansService(db).generate(
            match_ids=body.match_ids,
            include_kicked_off=body.include_kicked_off,
            parlay_types=tuple(body.parlay_types),
            research_min_ev=body.research_min_ev,
            model_slate=slate,
        ).as_dict()

    @app.post("/api/parlays/mixed")
    def parlays_mixed(body: MixedParlayRequest, db: Session = Depends(get_db)) -> dict:
        try:
            return MixedParlayService(db).build(
                [LegInput(**leg.model_dump()) for leg in body.legs],
                sizes=body.sizes,
                stake_per_ticket=body.stake_per_ticket,
                multiplier=body.multiplier,
            ).as_dict()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": "BAD_REQUEST", "message": str(exc)}) from exc

    @app.get("/api/markets/{match_id}")
    def all_markets(match_id: int, sandbox: bool = Query(False), db: Session = Depends(get_db)) -> dict:
        match = db.get(m.Match, match_id)
        if match is None:
            raise HTTPException(status_code=404, detail="match not found")
        sandbox = sandbox or match.data_tier == DataTier.SIMULATED.value
        pred = PredictMatch(db).predict(match_id, sandbox=sandbox).as_dict()
        plays = {
            pt: EvaluateValue(db)
            .evaluate(match_id, market_type="jc_sp", play_type=pt, sandbox=sandbox, persist=False)
            .as_dict()
            for pt in PLAY_TYPES
        }
        return {"prediction": pred, "plays": plays, "freezes": list_freezes(db, match_id)}

    @app.post("/api/freeze/{match_id}")
    def freeze(match_id: int, body: FreezeRequest | None = None, db: Session = Depends(get_db)) -> dict:
        body = body or FreezeRequest()
        try:
            return freeze_prediction(db, match_id, role=body.role, note=body.note)
        except FreezeError as exc:
            status = 404 if exc.code == "NOT_FOUND" else 409
            raise HTTPException(
                status_code=status,
                detail={"code": exc.code, "message": str(exc), "existing": exc.existing},
            ) from exc

    @app.get("/api/freeze/{match_id}")
    def get_freezes(match_id: int, db: Session = Depends(get_db)) -> list[dict]:
        return list_freezes(db, match_id)

    def _imports_root() -> Path:
        return Path(__file__).resolve().parents[3] / "data" / "imports"

    @app.get("/api/import/bundles")
    def import_bundles() -> list[dict]:
        root = _imports_root()
        out = []
        for tier in ("live", "sandbox"):
            base = root / tier
            if not base.is_dir():
                continue
            for d in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith(".")):
                out.append(
                    {
                        "name": d.name,
                        "tier": tier,
                        "path": f"{tier}/{d.name}",
                        "has_matches": (d / "matches.csv").is_file(),
                    }
                )
        return out

    @app.post("/api/import/named")
    def import_named(body: NamedImportRequest, db: Session = Depends(get_db)) -> dict:
        """Import by short name under data/imports/{tier}/{name} — preferred UI entry."""
        if body.tier not in {"live", "sandbox"}:
            raise HTTPException(status_code=400, detail="tier must be live or sandbox")
        name = Path(body.name).name  # strip any path segments
        if not name or name.startswith("."):
            raise HTTPException(status_code=400, detail="invalid bundle name")
        path = (_imports_root() / body.tier / name).resolve()
        root = _imports_root().resolve()
        if root not in path.parents and path != root:
            raise HTTPException(status_code=400, detail="bundle outside imports root")
        if not path.is_dir():
            raise HTTPException(
                status_code=404,
                detail={"code": "BUNDLE_NOT_FOUND", "message": f"找不到赛日包 {body.tier}/{name}"},
            )
        sandbox = body.tier == "sandbox" or is_sandbox_path(path)
        force_tier = DataTier.SIMULATED if sandbox else forced_tier_for_path(path)
        adapter = CsvExcelAdapter(path, force_tier=force_tier)
        result = ImportService(db).import_bundle(
            adapter, FetchWindow(), source_path=str(path)
        )
        return {
            "adapter": adapter.name,
            "sandbox": sandbox,
            "force_tier": force_tier.value,
            "name": name,
            "tier": body.tier,
            "path": relative_data_path(path),
            "result": result.__dict__,
            "adapter_health": adapter.health().__dict__,
        }

    @app.post("/api/import/sp-pack")
    def import_sp_pack(body: SpPackImportRequest, db: Session = Depends(get_db)) -> dict:
        """Merge OCR SP JSON into a verified bundle (team check; conflicts rejected)."""
        import json

        from app.application.sp_pack_import import (
            legs_from_ocr_doc,
            merge_sp_pack,
            write_report_files,
        )

        if body.tier not in {"live", "sandbox"}:
            raise HTTPException(status_code=400, detail="tier must be live or sandbox")
        name = Path(body.bundle_name).name
        bundle = (_imports_root() / body.tier / name).resolve()
        root = _imports_root().resolve()
        if root not in bundle.parents and bundle != root:
            raise HTTPException(status_code=400, detail="bundle outside imports root")
        if not bundle.is_dir():
            raise HTTPException(status_code=404, detail=f"bundle not found: {body.tier}/{name}")

        ocr_dir = path_inside_data(Path(body.ocr_dir)) if body.ocr_dir else (bundle / "source" / "sp_import")
        ocr_dir = path_inside_data(ocr_dir)
        if bundle not in ocr_dir.parents and ocr_dir != bundle:
            raise HTTPException(status_code=400, detail="ocr dir must stay inside the bundle")
        if not ocr_dir.is_dir():
            raise HTTPException(status_code=404, detail="ocr dir not found")
        legs = []
        loaded = []
        for p in sorted(ocr_dir.glob("ocr_*.json")):
            doc = json.loads(p.read_text(encoding="utf-8"))
            play = doc.get("play_type") or p.stem.replace("ocr_", "")
            legs.extend(legs_from_ocr_doc(doc, play_type=play, source_file=p.name))
            loaded.append(p.name)
        if not legs:
            raise HTTPException(status_code=400, detail="no OCR SP legs found")

        report = merge_sp_pack(bundle=bundle, legs=legs, dry_run=body.dry_run)
        report_path = write_report_files(
            bundle, report, {"api": True, "loaded": loaded, "dry_run": body.dry_run}
        )
        out: dict = {
            "bundle": relative_data_path(bundle),
            "loaded": loaded,
            "report": report.as_dict(),
            "report_path": relative_data_path(report_path) if report_path else None,
            "dry_run": body.dry_run,
        }
        if body.then_import_bundle and not body.dry_run:
            sandbox = body.tier == "sandbox" or is_sandbox_path(bundle)
            force_tier = DataTier.SIMULATED if sandbox else forced_tier_for_path(bundle)
            adapter = CsvExcelAdapter(bundle, force_tier=force_tier)
            result = ImportService(db).import_bundle(
                adapter, FetchWindow(), source_path=str(bundle)
            )
            out["import_result"] = result.__dict__
        return out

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
            db, model_version=body.model_version or DEFAULT_MODEL_VERSION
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
        path = path_inside_data(Path(body.path))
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
        jc_only: bool = Query(True),
    ) -> list[dict]:
        return list_matches_enriched(db, include_simulated=include_simulated, jc_only=jc_only)

    @app.get("/api/matches/{match_id}")
    def get_match(match_id: int, db: Session = Depends(get_db)) -> dict:
        detail = match_detail(db, match_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="match not found")
        return detail

    @app.get("/api/matches/{match_id}/completeness")
    def match_completeness(match_id: int, db: Session = Depends(get_db)) -> dict:
        report = AssessCompleteness(db).assess(match_id)
        return report.as_dict()

    @app.post("/api/bootstrap/sandbox")
    def bootstrap_sandbox(db: Session = Depends(get_db)) -> dict:
        """Load packaged simulated fixtures for UI demo (never official)."""
        app_root = Path(__file__).resolve().parents[3]
        root = app_root / "data" / "fixtures" / "tests" / "complete"
        demo = app_root / "data" / "imports" / "sandbox" / "demo_matchday"
        if not root.is_dir():
            raise HTTPException(status_code=500, detail="fixture missing")
        # Drop prior simulated child rows so repeated UI bootstrap stays idempotent.
        from sqlalchemy import delete

        db.execute(delete(m.Odds).where(m.Odds.data_tier == DataTier.SIMULATED.value))
        db.execute(delete(m.Injury).where(m.Injury.data_tier == DataTier.SIMULATED.value))
        db.flush()
        adapter = CsvExcelAdapter(root, force_tier=DataTier.SIMULATED)
        result = ImportService(db).import_bundle(
            adapter, FetchWindow(), source_path=str(root)
        )
        if demo.is_dir():
            ImportService(db).import_bundle(
                CsvExcelAdapter(demo, force_tier=DataTier.SIMULATED),
                FetchWindow(),
                source_path=str(demo),
            )
        return {
            "sandbox": True,
            "force_tier": DataTier.SIMULATED.value,
            "path": relative_data_path(root),
            "result": result.__dict__,
            "note": "演示数据，非分析结论 / 不可作为官方校准",
        }

    @app.post("/api/export/analysis/{match_id}")
    def export_analysis(
        match_id: int,
        market_type: str = Query("jc_sp"),
        sandbox: bool = Query(True),
        db: Session = Depends(get_db),
    ) -> Response:
        detail = match_detail(db, match_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="match not found")
        pred = PredictMatch(db).predict(match_id, sandbox=sandbox).as_dict()
        value = EvaluateValue(db).evaluate(
            match_id, market_type=market_type, sandbox=sandbox, persist=False
        ).as_dict()
        raw = build_analysis_workbook(
            {"match": detail["match"], "prediction": pred, "value": value}
        )
        return Response(
            content=raw,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="analysis_{match_id}.xlsx"'
            },
        )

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

    from app.api.rc051_routes import mount_rc051

    if rc051_enabled is None:
        rc051_enabled = os.environ.get("FP_RC051_ENABLED") == "1"
    mount_rc051(app, enabled=rc051_enabled, store_path=rc051_store_path or os.environ.get("FP_RC051_STORE"))
    return app
