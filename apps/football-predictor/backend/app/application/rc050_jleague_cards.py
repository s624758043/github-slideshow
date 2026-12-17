"""J.League match-card observation adapter. No results exporter or polling."""

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from html import unescape
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import rc050_source_evidence as evidence

CARD_BASE = "https://data.j-league.or.jp/SFMS02/?match_card_id="
CARD_ID = re.compile(r"[1-9][0-9]{0,11}")
SCORE = r"[0-9]{1,2}"
LEAGUES = {"1": "j1", "2": "j2", "3": "j3"}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _card_url(card_id: str) -> str:
    if not isinstance(card_id, str) or not CARD_ID.fullmatch(card_id):
        raise ValueError("INVALID_MATCH_CARD_ID")
    return CARD_BASE + card_id


def _text(markup: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", unescape(re.sub(r"<[^>]*>", "", markup))).split())


def _single(pattern: str, markup: str):
    values = re.findall(pattern, markup, re.S)
    if len(values) == 1:
        return values[0]
    return None


def parse_card(raw: bytes, url: str) -> dict:
    """Extract only identifiable values; absence never creates a score or end clock."""
    evidence.source_url(evidence.JLEAGUE, url)
    page = raw.decode("utf-8-sig")
    if not re.search(r'<h2 class="t-base">\s*公式記録\s*</h2>', page):
        raise ValueError("JLEAGUE_OFFICIAL_CARD_MISSING")
    heading_values = {_text(value) for value in re.findall(r'<p class="t-txt">(.*?)</p>', page, re.S)}
    regular = set()
    for heading in heading_values:
        reg = re.fullmatch(r"(20[0-9]{2})(?:/([0-9]{2}))?明治安田J([123])リーグ\s+第.+", heading)
        if reg:
            year, end, division = reg.groups()
            regular.add((f"{year}/{end}" if end else year, LEAGUES[division]))
    season, league = regular.pop() if len(regular) == 1 else (None, None)
    board = _single(r'<div class="score-board-main">.*?<table>(.*?)</table>', page) or ""
    split = {}
    for label in ("前半", "後半"):
        scores = _single(
            rf'<dd class="left-area">\s*({SCORE})\s*</dd>\s*'
            rf'<dt class="png-bg">\s*{label}\s*</dt>\s*'
            rf'<dd class="right-area">\s*({SCORE})\s*</dd>', board
        )
        split[label] = tuple(map(int, scores)) if scores else None
    totals = re.findall(r'<td class="score" rowspan="2">\s*(' + SCORE + r")\s*</td>", board)
    # Even where a cup publishes HT, a main scoreboard can include ET or shootouts.
    # Only the audited regular league heading plus two period scores matching the
    # final scoreboard attests 90-minute FT. Do not treat a 90' event as a wall clock.
    ht, second = split["前半"], split["後半"]
    ft = None
    if league and ht is not None and second is not None and len(totals) == 2:
        total = tuple(map(int, totals))
        if total == tuple(h + s for h, s in zip(ht, second)) and not re.search(r"延長|PK", board):
            ft = total
    clubs = []
    for side in ("l", "r"):
        # Official club profile key; not the numeric team_ids key of the search form.
        clubs.append(_single(
            rf'<th id="team-name-{side}"[^>]*>\s*<a href="https?://www\.jleague\.jp/club/([a-z0-9-]+)/profile/"',
            board
        ))
    if clubs[0] == clubs[1]:
        clubs = [None, None]
    kick = _single(r"<th>日付</th>\s*<th>キックオフ時刻</th>.*?</thead>\s*<tbody>\s*<tr>"
                   r"\s*<td>\s*([0-9]{4}/[0-9]{2}/[0-9]{2})\s*</td>\s*<td>\s*([0-9]{2}:[0-9]{2})\s*</td>", page)
    stamp = None
    if kick:
        local = datetime.strptime(" ".join(kick), "%Y/%m/%d %H:%M")
        stamp = local.replace(tzinfo=timezone(timedelta(hours=9))).astimezone(timezone.utc).isoformat()
    return {
        "source_match_id": url.removeprefix(CARD_BASE), "league_id": league, "season_id": season,
        "home_team_id": clubs[0], "away_team_id": clubs[1], "team_id_namespace": "jleague_official_club_slug",
        "kickoff_at": stamp, "ht": ht, "ft_90": ft, "completed_at_90": None,
    }


def fetch_card(card_id: str) -> tuple[str, str, bytes]:
    """Single public match-card GET. No redirects, retries, or arbitrary URLs."""
    url = _card_url(card_id)
    request = Request(url, headers={"User-Agent": "RC050-SourceReview/1.0", "Accept-Encoding": "identity"})
    with build_opener(_NoRedirect()).open(request, timeout=12) as response:
        if response.status != 200 or response.geturl() != url or response.headers.get_content_type() != "text/html":
            raise ValueError("JLEAGUE_RESPONSE_INVALID")
        raw = response.read(evidence.MAX_RAW + 1)
        collected_at = evidence.utc_now()
    if not raw or len(raw) > evidence.MAX_RAW:
        raise ValueError("EVIDENCE_SIZE_INVALID")
    parse_card(raw, url)
    return url, collected_at, raw


def probe(card_ids: list[str], *, inbox=None, receipt_id=None, retention_reference=None) -> dict:
    if not 1 <= len(card_ids) <= 8 or len(set(card_ids)) != len(card_ids):
        raise ValueError("JLEAGUE_PROBE_REQUIRES_1_TO_8_DISTINCT_CARDS")
    for card_id in card_ids:
        _card_url(card_id)
    if any(v is not None for v in (inbox, receipt_id, retention_reference)) and not all(
        v is not None for v in (inbox, receipt_id, retention_reference)
    ):
        raise ValueError("RETENTION_REQUIRES_INBOX_RECEIPT_ID_AND_REFERENCE")
    if inbox is not None:
        evidence._retention(retention_reference)
        if not evidence.RECEIPT_ID.fullmatch(receipt_id):
            raise ValueError("INVALID_RECEIPT_ID")
    records, notes = [], []
    for card_id in card_ids:
        url, collected_at, raw = fetch_card(card_id)
        card = parse_card(raw, url)
        check = evidence.sha256(raw)
        notes.append({"card": card, "source_url": url, "collected_at": collected_at,
                      "sha256": check, "size_bytes": len(raw), "status": "blocked",
                      "blocked_fields": [field for field in evidence.FIELDS if card.get(field) is None]})
        if inbox is not None:
            records.append((url, collected_at, evidence.PUBLIC_METHOD, raw))
    manifest = None
    if records:
        bundle = evidence.build(evidence.JLEAGUE, retention_reference, records)
        manifest = str(evidence.publish(inbox, receipt_id, bundle))
    return {"manifest": manifest, "raw_retained": bool(manifest), "observations": notes,
            "first_seen_qualification": "requires_retained_version_evidence"}


def inspect(manifests, *, allow_synthetic=False):
    """Derive first retained observation of each distinct HT, FT and joint episode.

    Identical score snapshots with new HTML bytes do not start a new episode.
    A demonstrable A→B→A correction does. A missing component attests nothing
    about that component's version, and cannot start a joint version.
    """
    grouped, modes = {}, set()
    for manifest in manifests:
        bundle = evidence.verify(manifest, allow_synthetic=allow_synthetic)
        if bundle.manifest["source_name"] != evidence.JLEAGUE:
            raise ValueError("JLEAGUE_EVIDENCE_REQUIRED")
        modes.add(bundle.manifest["captures"][0]["capture_method"])
        if len(modes) != 1:
            raise ValueError("MIXED_CAPTURE_MODES")
        for item in bundle.manifest["captures"]:
            raw, url = bundle.blobs[item["sha256"]], item["source_url"]
            card = parse_card(raw, url)
            card_id = card["source_match_id"]
            versions = grouped.setdefault(card_id, {})
            stamp = evidence.utc(item["collected_at"])
            at_stamp = versions.get(stamp)
            if at_stamp and at_stamp[1]["sha256"] != item["sha256"]:
                raise ValueError("AMBIGUOUS_SAME_TIME_CARD_CAPTURES")
            versions[stamp] = (card, item)
    result = []
    for card_id, versions in sorted(grouped.items()):
        previous, episodes = {}, {"ht": [], "ft_90": [], "joint": []}
        snapshots = []
        for stamp, (card, item) in sorted(versions.items()):
            context = [card[k] for k in ("league_id", "season_id", "home_team_id", "away_team_id", "kickoff_at")]
            if (card["ht"] is not None or card["ft_90"] is not None) and card["kickoff_at"] and (
                stamp <= evidence.utc(card["kickoff_at"])
            ):
                raise ValueError("SCORE_OBSERVATION_BEFORE_KICKOFF")
            scores = {k: card[k] for k in ("ht", "ft_90")}
            scores["joint"] = (card["ht"], card["ft_90"]) if all(s is not None for s in scores.values()) else None
            if scores["joint"] is None and "joint" in previous:
                # Evidence that a known component changed also disproves continuity
                # of the old joint version, even if the other component is absent.
                joint_context, joint_scores = previous["joint"]
                if context != joint_context or any(
                    scores[kind] is not None and scores[kind] != joint_scores[i]
                    for i, kind in enumerate(("ht", "ft_90"))
                ):
                    del previous["joint"]
            for kind, score in scores.items():
                if score is not None and previous.get(kind) != (context, score):
                    episodes[kind].append({"score": score, "first_seen_at": stamp.isoformat(),
                                           "sha256": item["sha256"], "source_url": item["source_url"]})
                    previous[kind] = (context, score)
            snapshots.append({"card": card, "collected_at": stamp.isoformat(), "sha256": item["sha256"],
                              "source_url": item["source_url"]})
        latest = snapshots[-1]["card"]
        missing = [k for k in evidence.FIELDS[:-1] if latest[k] is None]
        if latest["ht"] is None or latest["ft_90"] is None:
            missing.append("version_first_seen_at")
        result.append({"source_match_id": card_id, "status": "blocked", "blocked_fields": missing,
                       "synthetic": evidence.SYNTHETIC_METHOD in modes,
                       "versions": episodes, "observations": snapshots})
    return result
