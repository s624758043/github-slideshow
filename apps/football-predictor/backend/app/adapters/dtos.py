"""Shared DTO / enum types for data adapters (no prediction logic)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional, Sequence


class DataTier(str, Enum):
    OFFICIAL = "official"
    MANUAL = "manual"
    SIMULATED = "simulated"


class DataStatus(str, Enum):
    OK = "ok"
    MISSING = "missing"
    STALE = "stale"
    UNCONFIRMED = "unconfirmed"
    CONFLICT = "conflict"


class ConfirmState(str, Enum):
    CONFIRMED = "confirmed"
    RUMOURED = "rumoured"
    UNKNOWN = "unknown"


class MarketType(str, Enum):
    JC_SP = "jc_sp"
    OVERSEAS = "overseas"
    EXCHANGE = "exchange"


@dataclass(frozen=True)
class Provenance:
    source_name: str
    source_url: Optional[str]
    collected_at: datetime
    data_tier: DataTier
    data_status: DataStatus

    def require_complete(self) -> None:
        if not self.source_name or not str(self.source_name).strip():
            raise ValueError("provenance.source_name is required")
        if self.collected_at is None:
            raise ValueError("provenance.collected_at is required")


@dataclass(frozen=True)
class FetchWindow:
    date_from: Optional[datetime] = None
    date_to: Optional[datetime] = None
    league_codes: Optional[Sequence[str]] = None
    jc_issue: Optional[str] = None


@dataclass(frozen=True)
class MatchRef:
    external_match_key: str
    jc_match_no: Optional[str]
    kickoff_at: datetime
    home_team_key: str
    away_team_key: str
    league_code: Optional[str]
    handicap_line: Optional[float]
    provenance: Provenance
    season_name: Optional[str] = None
    fixture_ref: Optional[str] = None
    fixture_verify_status: Optional[str] = None
    home_team_name: Optional[str] = None
    away_team_name: Optional[str] = None
    match_date: Optional[str] = None


@dataclass(frozen=True)
class MatchResultDTO:
    external_match_key: str
    ht_home_goals: Optional[int]
    ht_away_goals: Optional[int]
    ft_home_goals: int
    ft_away_goals: int
    provenance: Provenance


@dataclass(frozen=True)
class OddsDTO:
    external_match_key: str
    market_type: MarketType
    play_type: str
    selection_key: str
    odds_decimal: float
    handicap_line: Optional[float]
    provenance: Provenance


@dataclass(frozen=True)
class StandingDTO:
    league_code: str
    season_name: str
    team_key: str
    as_of: datetime
    played: Optional[int]
    points: Optional[int]
    goal_diff: Optional[int]
    rank: Optional[int]
    provenance: Provenance


@dataclass(frozen=True)
class InjuryDTO:
    team_key: str
    player_name: str
    status: Optional[str]
    confirm_state: ConfirmState
    external_match_key: Optional[str]
    provenance: Provenance
    none_confirmed: bool = False  # True = explicit "no injuries" attestation row


@dataclass(frozen=True)
class LineupDTO:
    external_match_key: str
    team_key: str
    player_name: str
    role: Optional[str]
    confirm_state: ConfirmState
    provenance: Provenance


@dataclass(frozen=True)
class ContextDTO:
    external_match_key: str
    home_motivation: Optional[str]
    away_motivation: Optional[str]
    travel_km: Optional[float]
    rest_days_home: Optional[int]
    rest_days_away: Optional[int]
    weather_note: Optional[str]
    provenance: Provenance


@dataclass
class AdapterHealth:
    adapter_name: str
    capabilities: dict[str, bool] = field(default_factory=dict)
    last_collected_at: Optional[datetime] = None
    error_count: int = 0
    row_counts: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
