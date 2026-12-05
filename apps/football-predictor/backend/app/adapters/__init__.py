"""Data source adapters — no dependency on prediction domain."""

from app.adapters.csv_excel import CsvExcelAdapter
from app.adapters.dtos import (
    AdapterHealth,
    ConfirmState,
    DataStatus,
    DataTier,
    FetchWindow,
    InjuryDTO,
    MarketType,
    MatchRef,
    MatchResultDTO,
    OddsDTO,
    Provenance,
    StandingDTO,
)
from app.adapters.protocol import DataSourceAdapter

__all__ = [
    "AdapterHealth",
    "ConfirmState",
    "CsvExcelAdapter",
    "DataSourceAdapter",
    "DataStatus",
    "DataTier",
    "FetchWindow",
    "InjuryDTO",
    "MarketType",
    "MatchRef",
    "MatchResultDTO",
    "OddsDTO",
    "Provenance",
    "StandingDTO",
]
