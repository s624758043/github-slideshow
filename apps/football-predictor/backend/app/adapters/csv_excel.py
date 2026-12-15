"""CsvExcelAdapter — Excel/CSV only; never fabricates match/injury/SP data."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

import pandas as pd

from app.adapters.dtos import (
    AdapterHealth,
    ConfirmState,
    ContextDTO,
    DataStatus,
    DataTier,
    FetchWindow,
    InjuryDTO,
    LineupDTO,
    MarketType,
    MatchRef,
    MatchResultDTO,
    OddsDTO,
    Provenance,
    StandingDTO,
)

SANDBOX_DIR_MARKERS = ("sandbox", "fixtures/tests", "fixtures\\tests")


class AdapterError(ValueError):
    """Raised when a required column is missing or a row cannot be parsed."""


def _written_date(value: Any) -> Optional[str]:
    """Calendar day as written, YYYY-MM-DD. Does not parse the clock as UTC."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    if len(text) < 10 or text[4] != "-" or text[7] != "-":
        return None
    day = text[:10]
    try:
        date.fromisoformat(day)
    except ValueError:
        return None
    return day


def _parse_dt(value: Any, *, field_name: str) -> datetime:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        raise AdapterError(f"missing datetime for {field_name}")
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    ts = pd.to_datetime(value, utc=True)
    if pd.isna(ts):
        raise AdapterError(f"invalid datetime for {field_name}: {value!r}")
    return ts.to_pydatetime()


def _opt_str(value: Any) -> Optional[str]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    s = str(value).strip()
    return s or None


def _req_str(value: Any, field: str) -> str:
    s = _opt_str(value)
    if not s:
        raise AdapterError(f"missing required field: {field}")
    return s


def _opt_float(value: Any) -> Optional[float]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    return float(value)


def _opt_int(value: Any) -> Optional[int]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    return int(value)


def _req_int(value: Any, field: str) -> int:
    v = _opt_int(value)
    if v is None:
        raise AdapterError(f"missing required int field: {field}")
    return v


class CsvExcelAdapter:
    """Reads a directory of CSV/XLSX files with optional column_map.json."""

    RESOURCE_FILES = {
        "matches": ("matches.csv", "matches.xlsx"),
        "results": ("results.csv", "results.xlsx"),
        "odds": ("odds_jc_sp.csv", "odds.csv", "odds_jc_sp.xlsx"),
        "standings": ("standings.csv", "standings.xlsx"),
        "injuries": ("injuries.csv", "injuries.xlsx"),
        "lineups": ("lineups.csv", "lineups.xlsx"),
        "context": ("context.csv", "context.xlsx"),
        "external_lambdas": ("external_lambdas.csv",),
        "league_ht_priors": ("league_ht_priors.csv",),
    }

    def __init__(
        self,
        root: str | Path,
        *,
        force_tier: Optional[DataTier] = None,
        column_map: Optional[dict[str, dict[str, str]]] = None,
        adapter_name: Optional[str] = None,
    ) -> None:
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise AdapterError(f"import root does not exist: {self.root}")
        inferred = self._infer_tier(self.root)
        # Sandbox / test fixture paths always win as simulated.
        if inferred == DataTier.SIMULATED:
            self._force_tier: Optional[DataTier] = DataTier.SIMULATED
        else:
            self._force_tier = force_tier
        self._column_map = column_map or self._load_column_map()
        self._name = adapter_name or f"csv:{self.root.name}"
        self._errors: list[str] = []
        self._last_collected: Optional[datetime] = None
        self._row_counts: dict[str, int] = {}

    @property
    def name(self) -> str:
        return self._name

    @staticmethod
    def _infer_tier(root: Path) -> DataTier:
        path_str = str(root).replace("\\", "/").lower()
        if any(m in path_str for m in ("/sandbox", "/fixtures/tests")):
            return DataTier.SIMULATED
        return DataTier.MANUAL

    def _load_column_map(self) -> dict[str, dict[str, str]]:
        path = self.root / "column_map.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        return {}

    def _find_file(self, resource: str) -> Optional[Path]:
        for name in self.RESOURCE_FILES[resource]:
            p = self.root / name
            if p.exists():
                return p
        return None

    def _read_frame(self, resource: str) -> Optional[pd.DataFrame]:
        path = self._find_file(resource)
        if path is None:
            return None
        if path.suffix.lower() in {".xlsx", ".xls"}:
            df = pd.read_excel(path)
        else:
            df = pd.read_csv(path)
        mapping = self._column_map.get(resource, {})
        if mapping:
            df = df.rename(columns={v: k for k, v in mapping.items() if v in df.columns})
        self._row_counts[resource] = len(df)
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        if self._last_collected is None or mtime > self._last_collected:
            self._last_collected = mtime
        return df

    def _provenance_from_row(
        self,
        row: pd.Series,
        *,
        file_stem: str,
        file_path: Optional[Path],
        require_collected_at: bool = True,
    ) -> Provenance:
        source_name = _opt_str(row.get("source_name")) or f"csv:{file_stem}"
        source_url = _opt_str(row.get("source_url"))
        if source_url is None and file_path is not None:
            source_url = file_path.resolve().as_uri()

        raw_collected = row.get("collected_at")
        status = DataStatus.OK
        if raw_collected is None or (
            isinstance(raw_collected, float) and pd.isna(raw_collected)
        ):
            if require_collected_at:
                # Do not invent a timestamp silently as OK — mark stale if using mtime fallback
                if file_path is not None:
                    collected_at = datetime.fromtimestamp(
                        file_path.stat().st_mtime, tz=timezone.utc
                    )
                    status = DataStatus.STALE
                else:
                    raise AdapterError("collected_at missing and no file mtime")
            else:
                collected_at = datetime.now(timezone.utc)
                status = DataStatus.STALE
        else:
            collected_at = _parse_dt(raw_collected, field_name="collected_at")

        tier_raw = _opt_str(row.get("data_tier"))
        if self._force_tier is not None:
            tier = self._force_tier
        elif tier_raw:
            tier = DataTier(tier_raw)
        else:
            tier = DataTier.MANUAL

        status_raw = _opt_str(row.get("data_status"))
        if status_raw:
            status = DataStatus(status_raw)

        prov = Provenance(
            source_name=source_name,
            source_url=source_url,
            collected_at=collected_at,
            data_tier=tier,
            data_status=status,
        )
        prov.require_complete()
        return prov

    def fetch_matches(self, window: FetchWindow) -> Sequence[MatchRef]:
        df = self._read_frame("matches")
        if df is None:
            return []
        path = self._find_file("matches")
        required = [
            "external_match_key",
            "kickoff_at",
            "home_team_key",
            "away_team_key",
        ]
        for col in required:
            if col not in df.columns:
                raise AdapterError(f"matches missing column: {col}")

        out: list[MatchRef] = []
        for _, row in df.iterrows():
            kickoff = _parse_dt(row["kickoff_at"], field_name="kickoff_at")
            if window.date_from and kickoff < window.date_from:
                continue
            if window.date_to and kickoff > window.date_to:
                continue
            league = _opt_str(row.get("league_code"))
            if window.league_codes and league and league not in window.league_codes:
                continue
            explicit_day = _written_date(row.get("match_date"))
            written_day = explicit_day or _written_date(row.get("kickoff_at"))
            out.append(
                MatchRef(
                    external_match_key=_req_str(
                        row["external_match_key"], "external_match_key"
                    ),
                    jc_match_no=_opt_str(row.get("jc_match_no")),
                    kickoff_at=kickoff,
                    home_team_key=_req_str(row["home_team_key"], "home_team_key"),
                    away_team_key=_req_str(row["away_team_key"], "away_team_key"),
                    league_code=league,
                    handicap_line=_opt_float(row.get("handicap_line")),
                    season_name=_opt_str(row.get("season_name")),
                    provenance=self._provenance_from_row(
                        row, file_stem="matches", file_path=path
                    ),
                    fixture_ref=_opt_str(row.get("fixture_ref")),
                    fixture_verify_status=_opt_str(row.get("fixture_verify_status")),
                    home_team_name=_opt_str(row.get("home_team_name")),
                    away_team_name=_opt_str(row.get("away_team_name")),
                    match_date=written_day,
                )
            )
        return out

    def fetch_results(self, window: FetchWindow) -> Sequence[MatchResultDTO]:
        df = self._read_frame("results")
        if df is None:
            return []
        path = self._find_file("results")
        for col in ("external_match_key", "ft_home_goals", "ft_away_goals"):
            if col not in df.columns:
                raise AdapterError(f"results missing column: {col}")
        # Never fill missing goals with zeros
        out: list[MatchResultDTO] = []
        for _, row in df.iterrows():
            out.append(
                MatchResultDTO(
                    external_match_key=_req_str(
                        row["external_match_key"], "external_match_key"
                    ),
                    ht_home_goals=_opt_int(row.get("ht_home_goals")),
                    ht_away_goals=_opt_int(row.get("ht_away_goals")),
                    ft_home_goals=_req_int(row["ft_home_goals"], "ft_home_goals"),
                    ft_away_goals=_req_int(row["ft_away_goals"], "ft_away_goals"),
                    provenance=self._provenance_from_row(
                        row, file_stem="results", file_path=path
                    ),
                )
            )
        return out

    def fetch_odds(
        self, window: FetchWindow, market_type: MarketType
    ) -> Sequence[OddsDTO]:
        df = self._read_frame("odds")
        if df is None:
            return []
        path = self._find_file("odds")
        for col in (
            "external_match_key",
            "play_type",
            "selection_key",
            "odds_decimal",
        ):
            if col not in df.columns:
                raise AdapterError(f"odds missing column: {col}")

        out: list[OddsDTO] = []
        for _, row in df.iterrows():
            row_market = _opt_str(row.get("market_type")) or MarketType.JC_SP.value
            mt = MarketType(row_market)
            if mt != market_type:
                continue
            out.append(
                OddsDTO(
                    external_match_key=_req_str(
                        row["external_match_key"], "external_match_key"
                    ),
                    market_type=mt,
                    play_type=_req_str(row["play_type"], "play_type"),
                    selection_key=_req_str(row["selection_key"], "selection_key"),
                    odds_decimal=float(row["odds_decimal"]),
                    handicap_line=_opt_float(row.get("handicap_line")),
                    provenance=self._provenance_from_row(
                        row, file_stem="odds", file_path=path
                    ),
                )
            )
        # Discipline: all returned rows share market_type
        if any(o.market_type != market_type for o in out):
            raise AdapterError("fetch_odds mixed market_type")
        return out

    def fetch_standings(self, window: FetchWindow) -> Sequence[StandingDTO]:
        df = self._read_frame("standings")
        if df is None:
            return []
        path = self._find_file("standings")
        for col in ("league_code", "season_name", "team_key", "as_of"):
            if col not in df.columns:
                raise AdapterError(f"standings missing column: {col}")
        out: list[StandingDTO] = []
        for _, row in df.iterrows():
            out.append(
                StandingDTO(
                    league_code=_req_str(row["league_code"], "league_code"),
                    season_name=_req_str(row["season_name"], "season_name"),
                    team_key=_req_str(row["team_key"], "team_key"),
                    as_of=_parse_dt(row["as_of"], field_name="as_of"),
                    played=_opt_int(row.get("played")),
                    points=_opt_int(row.get("points")),
                    goal_diff=_opt_int(row.get("goal_diff")),
                    rank=_opt_int(row.get("rank")),
                    provenance=self._provenance_from_row(
                        row, file_stem="standings", file_path=path
                    ),
                )
            )
        return out

    def fetch_injuries(self, window: FetchWindow) -> Sequence[InjuryDTO]:
        df = self._read_frame("injuries")
        if df is None:
            return []
        path = self._find_file("injuries")
        for col in ("team_key", "player_name"):
            if col not in df.columns:
                raise AdapterError(f"injuries missing column: {col}")
        out: list[InjuryDTO] = []
        for _, row in df.iterrows():
            confirm_raw = _opt_str(row.get("confirm_state"))
            confirm = (
                ConfirmState(confirm_raw) if confirm_raw else ConfirmState.UNKNOWN
            )
            none_flag = str(row.get("none_confirmed", "")).strip().lower() in {
                "1",
                "true",
                "yes",
            }
            out.append(
                InjuryDTO(
                    team_key=_req_str(row["team_key"], "team_key"),
                    player_name=_req_str(row["player_name"], "player_name"),
                    status=_opt_str(row.get("status")),
                    confirm_state=confirm,
                    external_match_key=_opt_str(row.get("external_match_key")),
                    provenance=self._provenance_from_row(
                        row, file_stem="injuries", file_path=path
                    ),
                    none_confirmed=none_flag,
                )
            )
        return out

    def fetch_lineups(self, window: FetchWindow) -> Sequence[LineupDTO]:
        df = self._read_frame("lineups")
        if df is None:
            return []
        path = self._find_file("lineups")
        out: list[LineupDTO] = []
        for _, row in df.iterrows():
            confirm_raw = _opt_str(row.get("confirm_state"))
            confirm = (
                ConfirmState(confirm_raw) if confirm_raw else ConfirmState.UNKNOWN
            )
            out.append(
                LineupDTO(
                    external_match_key=_req_str(
                        row["external_match_key"], "external_match_key"
                    ),
                    team_key=_req_str(row["team_key"], "team_key"),
                    player_name=_req_str(row["player_name"], "player_name"),
                    role=_opt_str(row.get("role")),
                    confirm_state=confirm,
                    provenance=self._provenance_from_row(
                        row, file_stem="lineups", file_path=path
                    ),
                )
            )
        return out

    def fetch_context(self, window: FetchWindow) -> Sequence[ContextDTO]:
        df = self._read_frame("context")
        if df is None:
            return []
        path = self._find_file("context")
        out: list[ContextDTO] = []
        for _, row in df.iterrows():
            out.append(
                ContextDTO(
                    external_match_key=_req_str(
                        row["external_match_key"], "external_match_key"
                    ),
                    home_motivation=_opt_str(row.get("home_motivation")),
                    away_motivation=_opt_str(row.get("away_motivation")),
                    travel_km=_opt_float(row.get("travel_km")),
                    rest_days_home=_opt_int(row.get("rest_days_home")),
                    rest_days_away=_opt_int(row.get("rest_days_away")),
                    weather_note=_opt_str(row.get("weather_note")),
                    provenance=self._provenance_from_row(
                        row, file_stem="context", file_path=path
                    ),
                )
            )
        return out

    def fetch_external_lambdas(self) -> list[dict[str, Any]]:
        df = self._read_frame("external_lambdas")
        if df is None:
            return []
        path = self._find_file("external_lambdas")
        for col in ("external_match_key", "model_tag", "lambda_home", "lambda_away"):
            if col not in df.columns:
                raise AdapterError(f"external_lambdas missing column: {col}")
        out = []
        for _, row in df.iterrows():
            prov = self._provenance_from_row(row, file_stem="external_lambdas", file_path=path)
            out.append(
                {
                    "external_match_key": _req_str(row["external_match_key"], "external_match_key"),
                    "model_tag": _req_str(row["model_tag"], "model_tag"),
                    "lambda_home": float(row["lambda_home"]),
                    "lambda_away": float(row["lambda_away"]),
                    "note": _opt_str(row.get("note")),
                    "provenance": prov,
                }
            )
        return out

    def fetch_league_ht_priors(self) -> list[dict[str, Any]]:
        df = self._read_frame("league_ht_priors")
        if df is None:
            return []
        path = self._find_file("league_ht_priors")
        for col in ("league_code", "n_matches", "sum_ht_goals", "sum_ft_goals"):
            if col not in df.columns:
                raise AdapterError(f"league_ht_priors missing column: {col}")
        out = []
        for _, row in df.iterrows():
            prov = self._provenance_from_row(row, file_stem="league_ht_priors", file_path=path)
            out.append(
                {
                    "league_code": _req_str(row["league_code"], "league_code"),
                    "n_matches": _req_int(row["n_matches"], "n_matches"),
                    "sum_ht_goals": _req_int(row["sum_ht_goals"], "sum_ht_goals"),
                    "sum_ft_goals": _req_int(row["sum_ft_goals"], "sum_ft_goals"),
                    "window_from": _opt_str(row.get("window_from")),
                    "window_to": _opt_str(row.get("window_to")),
                    "provenance": prov,
                }
            )
        return out

    def health(self) -> AdapterHealth:
        caps = {k: self._find_file(k) is not None for k in self.RESOURCE_FILES}
        return AdapterHealth(
            adapter_name=self.name,
            capabilities=caps,
            last_collected_at=self._last_collected,
            error_count=len(self._errors),
            row_counts=dict(self._row_counts),
            notes=list(self._errors),
        )
