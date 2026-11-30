"""DataSourceAdapter protocol — adapters must not write to DB directly."""

from __future__ import annotations

from typing import Protocol, Sequence

from app.adapters.dtos import (
    AdapterHealth,
    ContextDTO,
    FetchWindow,
    InjuryDTO,
    LineupDTO,
    MarketType,
    MatchRef,
    MatchResultDTO,
    OddsDTO,
    StandingDTO,
)


class DataSourceAdapter(Protocol):
    @property
    def name(self) -> str: ...

    def fetch_matches(self, window: FetchWindow) -> Sequence[MatchRef]: ...

    def fetch_results(self, window: FetchWindow) -> Sequence[MatchResultDTO]: ...

    def fetch_odds(
        self, window: FetchWindow, market_type: MarketType
    ) -> Sequence[OddsDTO]: ...

    def fetch_standings(self, window: FetchWindow) -> Sequence[StandingDTO]: ...

    def fetch_injuries(self, window: FetchWindow) -> Sequence[InjuryDTO]: ...

    def fetch_lineups(self, window: FetchWindow) -> Sequence[LineupDTO]: ...

    def fetch_context(self, window: FetchWindow) -> Sequence[ContextDTO]: ...

    def health(self) -> AdapterHealth: ...
