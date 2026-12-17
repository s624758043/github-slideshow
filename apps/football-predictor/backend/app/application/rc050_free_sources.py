"""Candidate adapters for free historical football files.

Each source keeps its own rows. Nothing here is a formal SOURCE-01 qualification,
and no field is invented when the file leaves it blank.
"""

import csv
import hashlib
import json
import re

from app.application.rc050_jleague_cards import CARD_BASE, parse_card

QUALIFICATION = "candidate"
MONTHS = {name: i for i, name in enumerate(
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), start=1)}
DATE_LINE = re.compile(r"^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+([A-Z][a-z]{2})\s+(\d{1,2})(?:\s+(\d{4}))?\s*$")
MATCH_LINE = re.compile(
    r"^(?:(\d{2}:\d{2})\s+)?(.+?)\s+v\s+(.+?)(?:\s+(\d+)-(\d+)(?:\s+\((\d+)-(\d+)\))?)?\s*$")


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _row(**fields):
    fields.update(qualification=QUALIFICATION, formal_source=False)
    return fields


def _score(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not str(value).isdigit():
        raise ValueError("FREE_SOURCE_SCORE_NOT_AN_INTEGER")
    return int(value)


def describe_openfootball():
    return {
        "source_name": "openfootball", "qualification": QUALIFICATION,
        "license": "CC0-1.0",
        "license_url": "https://github.com/openfootball/england/blob/master/LICENSE.md",
        "data_owner": "openfootball/football.db publishers; public-domain dedication, no warranty",
        "automatic_download": "Git hosting limits apply; this adapter reads a local Football.TXT file and does not crawl.",
        "update_frequency": "Maintainer commits, not a live feed.",
        "history_versions": "Git history of the text file exists. The file itself has no per-match revision clock.",
        "covers_target_leagues": ["premier-league", "la-liga", "j1"],
        "blocks_source_01": [
            "no source match id", "kickoff timezone absent", "completed_at absent",
            "result first-available time absent", "no responsible approver",
        ],
    }


def parse_openfootball(text, *, source_url):
    league = season = None
    year = None
    current = None
    rows = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("= "):
            title = line[2:].strip()
            if "Premier League" in title:
                league, country = "premier-league", "GB-ENG"
            elif "Primera" in title:
                league, country = "la-liga", "ES"
            elif "J1" in title:
                league, country = "j1", "JP"
            else:
                league, country = None, None
            found = re.search(r"(20\d{2})(?:/(\d{2}))?", title)
            season = f"{found.group(1)}-{found.group(2)}" if found and found.group(2) else (found.group(1) if found else None)
            year = int(found.group(1)) if found else None
            continue
        if not league or line.startswith("#") or line.startswith("▪") or not line:
            continue
        dated = DATE_LINE.match(line)
        if dated:
            month, day, explicit = dated.groups()
            if explicit:
                year = int(explicit)
            if year and month in MONTHS:
                current = f"{year:04d}-{MONTHS[month]:02d}-{int(day):02d}"
            continue
        matched = MATCH_LINE.match(line)
        if not matched or current is None:
            continue
        clock, home, away, ft_h, ft_a, ht_h, ht_a = matched.groups()
        rows.append(_row(
            source_name="openfootball", source_url=source_url, country=country, league_id=league,
            season_id=season, source_match_id=None, home_name=home.strip(), away_name=away.strip(),
            kickoff_date=current, kickoff_time=clock, timezone=None,
            ft_home=_score(ft_h), ft_away=_score(ft_a), ht_home=_score(ht_h), ht_away=_score(ht_a),
            completed_at=None, result_first_available_at=None, raw_line_sha256=_sha(line),
        ))
    return rows


def describe_openligadb():
    return {
        "source_name": "openligadb", "qualification": QUALIFICATION,
        "license": "ODbL-1.0",
        "license_url": "https://www.openligadb.de/lizenz",
        "terms_url": "https://www.openligadb.de/nutzungsbedingungen",
        "data_owner": "OpenLigaDB community entries. Club names and logos are not licensed.",
        "automatic_download": "Fair use: poll getlastchangedate, cache, at most one full read per 30-60 seconds per league during live play, slower otherwise. Send a contact User-Agent.",
        "update_frequency": "Community edits. No public immutable history.",
        "history_versions": "The license FAQ states there is no public change history and no immutable snapshot.",
        "maintained_shortcuts": ["bl1", "bl2", "bl3", "dfb"],
        "covers_target_leagues": [],
        "blocks_source_01": [
            "no editorial verification", "no immutable result version",
            "Premier League, La Liga and J.League are not maintained shortcuts",
            "no responsible approver",
        ],
    }


def parse_openligadb(payload, *, source_url):
    matches = json.loads(payload) if isinstance(payload, str) else payload
    rows = []
    for match in matches:
        results = {item.get("resultTypeKind"): item for item in match.get("matchResults") or []}
        final, half = results.get("After90Minutes"), results.get("HalfTime")
        rows.append(_row(
            source_name="openligadb", source_url=source_url, country="DE",
            league_id=match.get("leagueShortcut"), season_id=str(match.get("leagueSeason")),
            source_match_id=str(match.get("matchID")) if match.get("matchID") is not None else None,
            home_name=(match.get("team1") or {}).get("teamName"),
            away_name=(match.get("team2") or {}).get("teamName"),
            kickoff_date=(match.get("matchDateTimeUTC") or "")[:10] or None,
            kickoff_time=(match.get("matchDateTimeUTC") or "")[11:16] or None,
            timezone="UTC" if match.get("matchDateTimeUTC") else None,
            ft_home=_score(final.get("pointsTeam1")) if final else None,
            ft_away=_score(final.get("pointsTeam2")) if final else None,
            ht_home=_score(half.get("pointsTeam1")) if half else None,
            ht_away=_score(half.get("pointsTeam2")) if half else None,
            completed_at=None, result_first_available_at=None,
            last_update_at=match.get("lastUpdateDateTime"),
            raw_line_sha256=_sha(json.dumps(match, sort_keys=True, ensure_ascii=False)),
        ))
    return rows


def describe_open_matchday():
    return {
        "source_name": "open_matchday", "qualification": QUALIFICATION,
        "license": "non-commercial compilation; no OSI license file",
        "license_url": "https://github.com/oladeeayo/open-matchday",
        "data_owner": "Compilation by the repository publisher. Upstream provider rights remain with the named source column.",
        "automatic_download": "README offers curl, zip and git. Upstream providers may impose their own limits.",
        "update_frequency": "Daily at 00:00 UTC for the published 2026/27 files.",
        "history_versions": "A shallow file has no per-match first-seen time. Git history is the file history, not an official result version.",
        "covers_target_leagues": ["premier-league", "la-liga", "j1"],
        "blocks_source_01": [
            "non-commercial and upstream rights unresolved", "no source match id",
            "kickoff clock uses a CET-1 convention, not a match timezone",
            "completed_at absent", "result first-available time absent",
        ],
    }


def parse_open_matchday(text, *, source_url, league_id, country, season_id):
    rows = []
    for record in csv.DictReader(text.splitlines()):
        rows.append(_row(
            source_name="open_matchday", source_url=source_url, upstream_source=record.get("source"),
            country=country, league_id=league_id, season_id=season_id, source_match_id=None,
            home_name=record.get("home"), away_name=record.get("away"),
            kickoff_date=record.get("date") or None, kickoff_time=record.get("time") or None,
            timezone=None, ft_home=_score(record.get("ft_home")), ft_away=_score(record.get("ft_away")),
            ht_home=_score(record.get("ht_home")), ht_away=_score(record.get("ht_away")),
            completed_at=None, result_first_available_at=None,
            raw_line_sha256=_sha(json.dumps(record, sort_keys=True, ensure_ascii=False)),
        ))
    return rows


def describe_jleague_official():
    return {
        "source_name": "jleague_official", "qualification": QUALIFICATION,
        "license": "copyright reserved; reproduction requires the right holder's permission",
        "license_url": "https://www.jleague.jp/general/copyright/",
        "data_owner": "J.League and related right holders",
        "automatic_download": "This adapter does not fetch. Bulk copying of official pages is not authorized here.",
        "update_frequency": "Official cards change on the site. A retained copy needs its own capture record.",
        "history_versions": "Only a caller-supplied card bytes can be parsed. Capture time is not invented.",
        "covers_target_leagues": ["j1", "j2", "j3"],
        "blocks_source_01": [
            "no permission to reproduce official content", "no retained raw version in this stage",
            "completed_at is absent on the card", "no responsible approver",
        ],
    }


def parse_jleague_official(raw, *, url):
    if not str(url).startswith(CARD_BASE):
        raise ValueError("JLEAGUE_URL_NOT_OFFICIAL_CARD")
    card = parse_card(raw if isinstance(raw, bytes) else raw.encode("utf-8"), url)
    ht, ft = card.get("ht"), card.get("ft_90")
    return _row(
        source_name="jleague_official", source_url=url, country="JP", league_id=card.get("league_id"),
        season_id=card.get("season_id"), source_match_id=card.get("source_match_id"),
        home_team_id=card.get("home_team_id"), away_team_id=card.get("away_team_id"),
        kickoff_date=(card.get("kickoff_at") or "")[:10] or None,
        kickoff_time=(card.get("kickoff_at") or "")[11:16] or None,
        timezone="Asia/Tokyo" if card.get("kickoff_at") else None,
        ft_home=None if not ft else ft[0], ft_away=None if not ft else ft[1],
        ht_home=None if not ht else ht[0], ht_away=None if not ht else ht[1],
        completed_at=card.get("completed_at_90"), result_first_available_at=None,
        raw_line_sha256=_sha(raw.decode("utf-8") if isinstance(raw, bytes) else raw),
    )


def quality(rows):
    groups = {}
    for row in rows:
        key = (row["source_name"], row.get("league_id"), row.get("season_id"))
        groups.setdefault(key, []).append(row)
    reports = []
    for (source, league, season), group in sorted(groups.items(), key=lambda item: tuple(str(x) for x in item[0])):
        ids = [row.get("source_match_id") for row in group if row.get("source_match_id")]
        digests = [row["raw_line_sha256"] for row in group if not row.get("source_match_id")]
        reports.append({
            "source_name": source, "league_id": league, "season_id": season, "matches": len(group),
            "full_time_coverage": sum(row.get("ft_home") is not None and row.get("ft_away") is not None for row in group) / len(group),
            "half_time_coverage": sum(row.get("ht_home") is not None and row.get("ht_away") is not None for row in group) / len(group),
            "missing_match_id": sum(not row.get("source_match_id") for row in group),
            "duplicate_matches": (len(ids) - len(set(ids))) + (len(digests) - len(set(digests))),
            "timezone_missing": sum(not row.get("timezone") for row in group),
            "completed_at_missing": sum(not row.get("completed_at") for row in group),
            "source_identity_conflicts": sum(1 for ident in set(ids) if len({
                (row.get("ft_home"), row.get("ft_away"), row.get("ht_home"), row.get("ht_away"))
                for row in group if row.get("source_match_id") == ident}) > 1),
        })
    return reports


def compare(bundles):
    """League-level coverage only. Rows are not joined across sources."""
    return {
        "identity_rule": "no_cross_source_string_merge",
        "score_agreement_rate": None,
        "cross_source_id_match_rate": 0.0,
        "reason": "These sources do not share a match id, so same-match score agreement is not calculated.",
        "by_source": quality([row for rows in bundles.values() for row in rows]),
    }
