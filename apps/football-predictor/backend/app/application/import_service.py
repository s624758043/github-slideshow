"""Import bundle from a DataSourceAdapter into SQLite."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.dtos import DataTier, FetchWindow, MarketType
from app.adapters.protocol import DataSourceAdapter
from app.gateways.sandbox import is_sandbox_path
from app.infrastructure import models as m


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


@dataclass
class ImportResult:
    matches: int = 0
    results: int = 0
    odds: int = 0
    standings: int = 0
    injuries: int = 0
    unresolved: int = 0
    deduplicated: int = 0
    conflicts: int = 0
    external_lambdas: int = 0
    league_ht_priors: int = 0
    forced_simulated: bool = False
    notes: list[str] = field(default_factory=list)


class ImportService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def import_bundle(
        self,
        adapter: DataSourceAdapter,
        window: Optional[FetchWindow] = None,
        *,
        allow_simulated_recommend: bool = False,  # reserved; production default False
        source_path: Optional[str] = None,
    ) -> ImportResult:
        window = window or FetchWindow()
        result = ImportResult()
        if source_path and is_sandbox_path(source_path):
            result.forced_simulated = True
            result.notes.append("sandbox path: all rows treated as simulated")

        key_to_match_id: dict[str, int] = {}

        for ref in adapter.fetch_matches(window):
            league = self._ensure_league(ref.league_code or "UNK", ref.league_code or "Unknown")
            season = self._ensure_season(league.id, ref.season_name or "default")
            home = self._ensure_team(league.id, ref.home_team_key, ref.home_team_name)
            away = self._ensure_team(league.id, ref.away_team_key, ref.away_team_name)
            existing = self.session.scalar(
                select(m.Match).where(m.Match.external_match_key == ref.external_match_key)
            )
            if existing is None:
                dup = self._same_fixture(league.id, home.id, away.id, _iso(ref.kickoff_at))
                if dup is not None:
                    # Multi-source merge: same league + home + away + kickoff date is one match.
                    key_to_match_id[ref.external_match_key] = dup.id
                    result.deduplicated += 1
                    result.notes.append(
                        f"dedup: {ref.external_match_key} → existing {dup.external_match_key}"
                    )
                    continue
            tier = ref.provenance.data_tier.value
            if result.forced_simulated:
                tier = DataTier.SIMULATED.value
            if existing is None:
                match = m.Match(
                    season_id=season.id,
                    external_match_key=ref.external_match_key,
                    jc_match_no=ref.jc_match_no,
                    kickoff_at=_iso(ref.kickoff_at),
                    home_team_id=home.id,
                    away_team_id=away.id,
                    handicap_line=ref.handicap_line,
                    data_tier=tier,
                    data_status=ref.provenance.data_status.value,
                    source_name=ref.provenance.source_name,
                    source_url=ref.provenance.source_url,
                    collected_at=_iso(ref.provenance.collected_at),
                    fixture_ref=ref.fixture_ref,
                    fixture_verify_status=ref.fixture_verify_status,
                    match_date=ref.match_date,
                )
                self.session.add(match)
                self.session.flush()
                key_to_match_id[ref.external_match_key] = match.id
                result.matches += 1
            else:
                existing.jc_match_no = ref.jc_match_no
                existing.data_tier = tier
                existing.data_status = ref.provenance.data_status.value
                existing.source_name = ref.provenance.source_name
                existing.source_url = ref.provenance.source_url
                existing.collected_at = _iso(ref.provenance.collected_at)
                existing.fixture_ref = ref.fixture_ref
                existing.fixture_verify_status = ref.fixture_verify_status
                if ref.match_date:
                    existing.match_date = ref.match_date
                key_to_match_id[ref.external_match_key] = existing.id
                result.matches += 1

        self.session.flush()

        for res in adapter.fetch_results(window):
            match_id = key_to_match_id.get(res.external_match_key) or self._match_id_by_key(
                res.external_match_key
            )
            if match_id is None:
                self._unresolved("match_result", res.external_match_key, "unknown match")
                result.unresolved += 1
                continue
            tier = (
                DataTier.SIMULATED.value
                if result.forced_simulated
                else res.provenance.data_tier.value
            )
            row = self.session.get(m.MatchResult, match_id)
            payload = dict(
                ht_home_goals=res.ht_home_goals,
                ht_away_goals=res.ht_away_goals,
                ft_home_goals=res.ft_home_goals,
                ft_away_goals=res.ft_away_goals,
                data_tier=tier,
                data_status=res.provenance.data_status.value,
                source_name=res.provenance.source_name,
                collected_at=_iso(res.provenance.collected_at),
            )
            if row is None:
                self.session.add(m.MatchResult(match_id=match_id, **payload))
                self.session.flush()
            elif (row.ft_home_goals, row.ft_away_goals) != (res.ft_home_goals, res.ft_away_goals):
                self._unresolved(
                    "match_result_conflict",
                    res.external_match_key,
                    f"kept {row.ft_home_goals}-{row.ft_away_goals} ({row.source_name}); "
                    f"rejected {res.ft_home_goals}-{res.ft_away_goals} ({res.provenance.source_name})",
                )
                result.conflicts += 1
                continue
            else:
                for k, v in payload.items():
                    if v is not None:
                        setattr(row, k, v)
            result.results += 1

        for odd in adapter.fetch_odds(window, MarketType.JC_SP):
            match_id = key_to_match_id.get(odd.external_match_key) or self._match_id_by_key(
                odd.external_match_key
            )
            if match_id is None:
                self._unresolved("odds", odd.external_match_key, "unknown match")
                result.unresolved += 1
                continue
            tier = (
                DataTier.SIMULATED.value
                if result.forced_simulated
                else odd.provenance.data_tier.value
            )
            collected = _iso(odd.provenance.collected_at)
            odd_filters = [
                m.Odds.match_id == match_id,
                m.Odds.market_type == odd.market_type.value,
                m.Odds.play_type == odd.play_type,
                m.Odds.selection_key == odd.selection_key,
            ]
            if odd.handicap_line is None:
                odd_filters.append(m.Odds.handicap_line.is_(None))
            else:
                odd_filters.append(m.Odds.handicap_line == odd.handicap_line)
            # Same selection from another source stays; a reprint set must not overwrite another.
            odd_filters.append(m.Odds.source_name == odd.provenance.source_name)
            existing_odd = self.session.scalar(select(m.Odds).where(*odd_filters))
            if existing_odd is None:
                self.session.add(
                    m.Odds(
                        match_id=match_id,
                        market_type=odd.market_type.value,
                        play_type=odd.play_type,
                        selection_key=odd.selection_key,
                        handicap_line=odd.handicap_line,
                        odds_decimal=odd.odds_decimal,
                        collected_at=collected,
                        source_name=odd.provenance.source_name,
                        data_tier=tier,
                        data_status=odd.provenance.data_status.value,
                    )
                )
            else:
                existing_odd.odds_decimal = odd.odds_decimal
                existing_odd.collected_at = collected
                existing_odd.source_name = odd.provenance.source_name
                existing_odd.data_tier = tier
                existing_odd.data_status = odd.provenance.data_status.value
            result.odds += 1

        for st in adapter.fetch_standings(window):
            league = self._ensure_league(st.league_code, st.league_code)
            season = self._ensure_season(league.id, st.season_name)
            team = self._ensure_team(league.id, st.team_key)
            tier = (
                DataTier.SIMULATED.value
                if result.forced_simulated
                else st.provenance.data_tier.value
            )
            existing = self.session.scalar(
                select(m.StandingSnapshot).where(
                    m.StandingSnapshot.season_id == season.id,
                    m.StandingSnapshot.team_id == team.id,
                    m.StandingSnapshot.as_of == _iso(st.as_of),
                )
            )
            fields = dict(
                played=st.played,
                points=st.points,
                goal_diff=st.goal_diff,
                rank=st.rank,
                source_name=st.provenance.source_name,
                collected_at=_iso(st.provenance.collected_at),
                data_tier=tier,
                data_status=st.provenance.data_status.value,
            )
            if existing is None:
                self.session.add(
                    m.StandingSnapshot(
                        season_id=season.id, team_id=team.id, as_of=_iso(st.as_of), **fields
                    )
                )
            else:
                for k, v in fields.items():
                    setattr(existing, k, v)
            result.standings += 1

        for inj in adapter.fetch_injuries(window):
            # Injuries may omit league; attach to any team with external_key or create under UNK
            team = self._find_team_by_key(inj.team_key)
            if team is None:
                league = self._ensure_league("UNK", "Unknown")
                team = self._ensure_team(league.id, inj.team_key)
            match_id = None
            if inj.external_match_key:
                match_id = key_to_match_id.get(
                    inj.external_match_key
                ) or self._match_id_by_key(inj.external_match_key)
            tier = (
                DataTier.SIMULATED.value
                if result.forced_simulated
                else inj.provenance.data_tier.value
            )
            collected = _iso(inj.provenance.collected_at)
            inj_q = select(m.Injury).where(
                m.Injury.team_id == team.id,
                m.Injury.player_name == inj.player_name,
            )
            if match_id is None:
                inj_q = inj_q.where(m.Injury.match_id.is_(None))
            else:
                inj_q = inj_q.where(m.Injury.match_id == match_id)
            existing_inj = self.session.scalar(inj_q)
            if existing_inj is None:
                self.session.add(
                    m.Injury(
                        team_id=team.id,
                        match_id=match_id,
                        player_name=inj.player_name,
                        status=inj.status,
                        confirm_state=inj.confirm_state.value,
                        none_confirmed=1 if inj.none_confirmed else 0,
                        source_name=inj.provenance.source_name,
                        source_url=inj.provenance.source_url,
                        collected_at=collected,
                        data_tier=tier,
                        data_status=inj.provenance.data_status.value,
                    )
                )
            else:
                existing_inj.status = inj.status
                existing_inj.confirm_state = inj.confirm_state.value
                existing_inj.none_confirmed = 1 if inj.none_confirmed else 0
                existing_inj.source_name = inj.provenance.source_name
                existing_inj.source_url = inj.provenance.source_url
                existing_inj.collected_at = collected
                existing_inj.data_tier = tier
                existing_inj.data_status = inj.provenance.data_status.value
            result.injuries += 1

        for lam in getattr(adapter, "fetch_external_lambdas", lambda: [])():
            match_id = key_to_match_id.get(lam["external_match_key"]) or self._match_id_by_key(
                lam["external_match_key"]
            )
            if match_id is None:
                self._unresolved("external_lambda", lam["external_match_key"], "unknown match")
                result.unresolved += 1
                continue
            prov = lam["provenance"]
            row = self.session.scalar(
                select(m.ExternalLambda).where(
                    m.ExternalLambda.match_id == match_id,
                    m.ExternalLambda.model_tag == lam["model_tag"],
                )
            )
            fields = dict(
                lambda_home=lam["lambda_home"],
                lambda_away=lam["lambda_away"],
                source_name=prov.source_name,
                source_url=prov.source_url,
                collected_at=_iso(prov.collected_at),
                data_tier=DataTier.SIMULATED.value if result.forced_simulated else prov.data_tier.value,
                note=lam["note"],
            )
            if row is None:
                self.session.add(
                    m.ExternalLambda(match_id=match_id, model_tag=lam["model_tag"], **fields)
                )
            else:
                for k, v in fields.items():
                    setattr(row, k, v)
            result.external_lambdas += 1

        for pri in getattr(adapter, "fetch_league_ht_priors", lambda: [])():
            league = self._ensure_league(pri["league_code"], pri["league_code"])
            prov = pri["provenance"]
            row = self.session.scalar(
                select(m.LeagueHtPrior).where(m.LeagueHtPrior.league_id == league.id)
            )
            fields = dict(
                n_matches=pri["n_matches"],
                sum_ht_goals=pri["sum_ht_goals"],
                sum_ft_goals=pri["sum_ft_goals"],
                window_from=pri["window_from"],
                window_to=pri["window_to"],
                source_name=prov.source_name,
                collected_at=_iso(prov.collected_at),
            )
            if row is None:
                self.session.add(m.LeagueHtPrior(league_id=league.id, **fields))
            else:
                for k, v in fields.items():
                    setattr(row, k, v)
            result.league_ht_priors += 1

        self.session.commit()
        _ = allow_simulated_recommend  # documented flag; gate enforced elsewhere
        return result

    def _ensure_league(self, code: str, name: str) -> m.League:
        row = self.session.scalar(select(m.League).where(m.League.code == code))
        if row:
            return row
        row = m.League(code=code, name=name)
        self.session.add(row)
        self.session.flush()
        return row

    def _ensure_season(self, league_id: int, name: str) -> m.Season:
        row = self.session.scalar(
            select(m.Season).where(m.Season.league_id == league_id, m.Season.name == name)
        )
        if row:
            return row
        row = m.Season(league_id=league_id, name=name)
        self.session.add(row)
        self.session.flush()
        return row

    def _same_fixture(
        self, league_id: int, home_id: int, away_id: int, kickoff_iso: str
    ) -> Optional[m.Match]:
        return self.session.scalar(
            select(m.Match)
            .join(m.Season, m.Season.id == m.Match.season_id)
            .where(
                m.Season.league_id == league_id,
                m.Match.home_team_id == home_id,
                m.Match.away_team_id == away_id,
                m.Match.kickoff_at.like(f"{kickoff_iso[:10]}%"),
            )
            .limit(1)
        )

    def _ensure_team(
        self, league_id: int, external_key: str, display_name: Optional[str] = None
    ) -> m.Team:
        row = self.session.scalar(
            select(m.Team).where(
                m.Team.league_id == league_id, m.Team.external_key == external_key
            )
        )
        if row:
            if display_name and row.name == external_key:
                row.name = display_name
            return row
        row = m.Team(
            league_id=league_id, external_key=external_key, name=display_name or external_key
        )
        self.session.add(row)
        self.session.flush()
        return row

    def _find_team_by_key(self, external_key: str) -> Optional[m.Team]:
        return self.session.scalar(
            select(m.Team).where(m.Team.external_key == external_key).limit(1)
        )

    def _match_id_by_key(self, key: str) -> Optional[int]:
        row = self.session.scalar(select(m.Match).where(m.Match.external_match_key == key))
        return row.id if row else None

    def backfill_match_dates(self, master_path: str) -> int:
        """Copy the master table's match_date onto rows keyed by match_id.

        The date is the source column. It is not parsed with utc=True.
        """
        updated = 0
        with open(master_path, newline="", encoding="utf-8-sig") as handle:
            for row in csv.DictReader(handle):
                key = (row.get("match_id") or "").strip()
                day = (row.get("match_date") or "").strip()
                if not key or not day:
                    continue
                date.fromisoformat(day)
                match = self.session.scalar(
                    select(m.Match).where(m.Match.external_match_key == key)
                )
                if match is None or match.match_date == day:
                    continue
                match.match_date = day
                updated += 1
        self.session.flush()
        return updated

    def _unresolved(self, entity_type: str, external_key: str, detail: str) -> None:
        self.session.add(
            m.UnresolvedEntity(
                entity_type=entity_type,
                external_key=external_key,
                detail=detail,
                created_at=datetime.now(timezone.utc).isoformat(),
            )
        )
