"""ORM models for M1 core tables (+ stubs needed by completeness)."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.infrastructure.db import Base


class League(Base):
    __tablename__ = "leagues"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)

    teams: Mapped[list["Team"]] = relationship(back_populates="league")
    seasons: Mapped[list["Season"]] = relationship(back_populates="league")


class Team(Base):
    __tablename__ = "teams"
    __table_args__ = (UniqueConstraint("league_id", "external_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    league_id: Mapped[Optional[int]] = mapped_column(ForeignKey("leagues.id"))
    external_key: Mapped[Optional[str]] = mapped_column(String)
    name: Mapped[str] = mapped_column(String, nullable=False)

    league: Mapped[Optional[League]] = relationship(back_populates="teams")


class Season(Base):
    __tablename__ = "seasons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    league_id: Mapped[Optional[int]] = mapped_column(ForeignKey("leagues.id"))
    name: Mapped[str] = mapped_column(String, nullable=False)
    start_date: Mapped[Optional[str]] = mapped_column(String)
    end_date: Mapped[Optional[str]] = mapped_column(String)

    league: Mapped[Optional[League]] = relationship(back_populates="seasons")


class Match(Base):
    __tablename__ = "matches"
    __table_args__ = (
        UniqueConstraint("season_id", "home_team_id", "away_team_id", "kickoff_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    season_id: Mapped[Optional[int]] = mapped_column(ForeignKey("seasons.id"))
    external_match_key: Mapped[Optional[str]] = mapped_column(String, unique=True)
    jc_match_no: Mapped[Optional[str]] = mapped_column(String)
    kickoff_at: Mapped[str] = mapped_column(String, nullable=False)
    home_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    away_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    handicap_line: Mapped[Optional[float]] = mapped_column(Float)
    round_no: Mapped[Optional[int]] = mapped_column(Integer)
    data_tier: Mapped[str] = mapped_column(String, nullable=False, default="manual")
    data_status: Mapped[str] = mapped_column(String, nullable=False, default="ok")
    source_name: Mapped[Optional[str]] = mapped_column(String)
    source_url: Mapped[Optional[str]] = mapped_column(String)
    collected_at: Mapped[Optional[str]] = mapped_column(String)


class MatchResult(Base):
    __tablename__ = "match_results"

    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id"), primary_key=True)
    ht_home_goals: Mapped[Optional[int]] = mapped_column(Integer)
    ht_away_goals: Mapped[Optional[int]] = mapped_column(Integer)
    ft_home_goals: Mapped[int] = mapped_column(Integer, nullable=False)
    ft_away_goals: Mapped[int] = mapped_column(Integer, nullable=False)
    data_tier: Mapped[str] = mapped_column(String, nullable=False)
    data_status: Mapped[str] = mapped_column(String, nullable=False)
    source_name: Mapped[Optional[str]] = mapped_column(String)
    collected_at: Mapped[Optional[str]] = mapped_column(String)


class StandingSnapshot(Base):
    __tablename__ = "standings_snapshots"
    __table_args__ = (UniqueConstraint("season_id", "team_id", "as_of"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    season_id: Mapped[int] = mapped_column(Integer, nullable=False)
    team_id: Mapped[int] = mapped_column(Integer, nullable=False)
    as_of: Mapped[str] = mapped_column(String, nullable=False)
    played: Mapped[Optional[int]] = mapped_column(Integer)
    points: Mapped[Optional[int]] = mapped_column(Integer)
    goal_diff: Mapped[Optional[int]] = mapped_column(Integer)
    rank: Mapped[Optional[int]] = mapped_column(Integer)
    source_name: Mapped[Optional[str]] = mapped_column(String)
    collected_at: Mapped[Optional[str]] = mapped_column(String)
    data_tier: Mapped[str] = mapped_column(String, nullable=False)
    data_status: Mapped[str] = mapped_column(String, nullable=False)


class Injury(Base):
    __tablename__ = "injuries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    team_id: Mapped[int] = mapped_column(Integer, nullable=False)
    match_id: Mapped[Optional[int]] = mapped_column(Integer)
    player_name: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[Optional[str]] = mapped_column(String)
    confirm_state: Mapped[str] = mapped_column(String, nullable=False)
    none_confirmed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_name: Mapped[Optional[str]] = mapped_column(String)
    source_url: Mapped[Optional[str]] = mapped_column(String)
    collected_at: Mapped[Optional[str]] = mapped_column(String)
    data_tier: Mapped[str] = mapped_column(String, nullable=False)
    data_status: Mapped[str] = mapped_column(String, nullable=False)


class Odds(Base):
    __tablename__ = "odds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id"), nullable=False)
    market_type: Mapped[str] = mapped_column(String, nullable=False)
    play_type: Mapped[str] = mapped_column(String, nullable=False)
    selection_key: Mapped[str] = mapped_column(String, nullable=False)
    handicap_line: Mapped[Optional[float]] = mapped_column(Float)
    odds_decimal: Mapped[float] = mapped_column(Float, nullable=False)
    implied_prob: Mapped[Optional[float]] = mapped_column(Float)
    collected_at: Mapped[str] = mapped_column(String, nullable=False)
    source_name: Mapped[Optional[str]] = mapped_column(String)
    data_tier: Mapped[str] = mapped_column(String, nullable=False)
    data_status: Mapped[str] = mapped_column(String, nullable=False)


class UnresolvedEntity(Base):
    __tablename__ = "unresolved_entities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entity_type: Mapped[str] = mapped_column(String, nullable=False)
    external_key: Mapped[str] = mapped_column(String, nullable=False)
    detail: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class AnalysisConclusion(Base):
    """Value / analysis conclusion — blocked when incomplete or simulated."""

    __tablename__ = "analysis_conclusions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[int] = mapped_column(Integer, nullable=False)
    market_type: Mapped[str] = mapped_column(String, nullable=False)
    play_type: Mapped[str] = mapped_column(String, nullable=False)
    selection_key: Mapped[str] = mapped_column(String, nullable=False)
    reason_json: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class ModelVersion(Base):
    __tablename__ = "model_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_tag: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    algo: Mapped[str] = mapped_column(String, nullable=False)
    param_json: Mapped[str] = mapped_column(Text, nullable=False)
    calibration_id: Mapped[Optional[str]] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text)


class TeamVenueIndexRow(Base):
    __tablename__ = "team_venue_indices"
    __table_args__ = (UniqueConstraint("team_id", "venue_side", "as_of", "model_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    team_id: Mapped[int] = mapped_column(Integer, nullable=False)
    venue_side: Mapped[str] = mapped_column(String, nullable=False)
    as_of: Mapped[str] = mapped_column(String, nullable=False)
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False)
    attack_index: Mapped[float] = mapped_column(Float, nullable=False)
    defense_index: Mapped[float] = mapped_column(Float, nullable=False)
    prior_strength: Mapped[Optional[float]] = mapped_column(Float)
    model_version: Mapped[str] = mapped_column(String, nullable=False)


class PredictionRun(Base):
    __tablename__ = "prediction_runs"
    __table_args__ = (
        UniqueConstraint("match_id", "model_version", "input_hash", "sandbox"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[int] = mapped_column(Integer, nullable=False)
    model_version: Mapped[str] = mapped_column(String, nullable=False)
    feature_cutoff: Mapped[str] = mapped_column(String, nullable=False)
    input_hash: Mapped[str] = mapped_column(String, nullable=False)
    lambda_home: Mapped[Optional[float]] = mapped_column(Float)
    lambda_away: Mapped[Optional[float]] = mapped_column(Float)
    lambda_home_ht: Mapped[Optional[float]] = mapped_column(Float)
    lambda_away_ht: Mapped[Optional[float]] = mapped_column(Float)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    sandbox: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class PredictionScoreCell(Base):
    __tablename__ = "prediction_score_matrix"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("prediction_runs.id"), nullable=False)
    home_goals: Mapped[int] = mapped_column(Integer, nullable=False)
    away_goals: Mapped[int] = mapped_column(Integer, nullable=False)
    is_tail: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prob: Mapped[float] = mapped_column(Float, nullable=False)


class PredictionMarket(Base):
    __tablename__ = "prediction_markets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("prediction_runs.id"), nullable=False)
    play_type: Mapped[str] = mapped_column(String, nullable=False)
    selection_key: Mapped[str] = mapped_column(String, nullable=False)
    handicap_line: Mapped[Optional[float]] = mapped_column(Float)
    prob: Mapped[float] = mapped_column(Float, nullable=False)


class UpsetMetricRow(Base):
    __tablename__ = "upset_metrics"

    run_id: Mapped[int] = mapped_column(ForeignKey("prediction_runs.id"), primary_key=True)
    favorite_side: Mapped[Optional[str]] = mapped_column(String)
    underdog_win: Mapped[Optional[float]] = mapped_column(Float)
    favorite_not_win: Mapped[Optional[float]] = mapped_column(Float)
    favorite_drop_points: Mapped[Optional[float]] = mapped_column(Float)
    handicap_upset: Mapped[Optional[float]] = mapped_column(Float)
    ht_upset: Mapped[Optional[float]] = mapped_column(Float)
    htft_reverse: Mapped[Optional[float]] = mapped_column(Float)
