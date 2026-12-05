"""Validate and merge play-level JC SP packs against a verified fixture bundle.

Rejects odds when jc_match_no is unknown or teams disagree with VERIFIED fixtures.
Never invents odds; never overwrites fixture VERIFIED rows.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from app.domain.markets import JC_SCORE_KEYS, JC_TOTAL_GOALS_KEYS

HTFT_KEYS = ("HH", "HD", "HA", "DH", "DD", "DA", "AH", "AD", "AA")
PLAY_KEYS = {
    "correct_score": set(JC_SCORE_KEYS),
    "total_goals": set(JC_TOTAL_GOALS_KEYS),
    "htft": set(HTFT_KEYS),
}

ALIASES = {
    "弗洛西诺内": "弗洛西诺",
    "弗洛西诺": "弗洛西诺",
    "阿尔克马尔": "阿尔克马",
    "阿尔克马": "阿尔克马",
    "斯特拉斯堡": "斯特拉斯",
    "斯特拉斯": "斯特拉斯",
    "布伦特福德": "布伦特",
    "布伦特": "布伦特",
    "伊普斯维奇": "伊普斯维奇",
    "伊普斯": "伊普斯维奇",
}


def _norm_team(name: str) -> str:
    s = (name or "").strip()
    s = ALIASES.get(s, s)
    s = re.sub(r"\s+", "", s)
    return s


def teams_match(shot_home: str, shot_away: str, fix_home: str, fix_away: str) -> bool:
    sh, sa = _norm_team(shot_home), _norm_team(shot_away)
    fh, fa = _norm_team(fix_home), _norm_team(fix_away)
    if not sh or not sa or not fh or not fa:
        return False
    if sh == fh and sa == fa:
        return True
    # allow verified name as substring of screenshot label (rank/suffix noise)
    return (fh in sh or sh in fh) and (fa in sa or sa in fa)


@dataclass
class SpLeg:
    jc_match_no: str
    home: str
    away: str
    play_type: str
    selection_key: str
    odds_decimal: float
    source_file: str = ""


@dataclass
class SpPackReport:
    imported: list[str] = field(default_factory=list)
    rejected_conflict: list[str] = field(default_factory=list)
    rejected_unknown: list[str] = field(default_factory=list)
    rejected_bad_key: list[str] = field(default_factory=list)
    missing_in_shots: list[str] = field(default_factory=list)
    extras_not_in_bundle: list[str] = field(default_factory=list)
    by_play: dict[str, list[str]] = field(default_factory=dict)
    odds_rows_added: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_verified_fixtures(bundle: Path) -> dict[str, dict[str, str]]:
    """Prefer source/fixtures.csv; fall back to matches.csv."""
    src = bundle / "source" / "fixtures.csv"
    out: dict[str, dict[str, str]] = {}
    if src.is_file():
        with src.open(encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                no = (r.get("jc_match_no") or "").strip()
                if not no:
                    continue
                out[no] = {
                    "home": (r.get("home_cn") or "").strip(),
                    "away": (r.get("away_cn") or "").strip(),
                    "verify": (r.get("fixture_verify_status") or "").strip(),
                    "ref": (r.get("fixture_ref") or "").strip(),
                }
        return out
    matches = bundle / "matches.csv"
    with matches.open(encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            no = (r.get("jc_match_no") or "").strip()
            if not no:
                continue
            out[no] = {
                "home": (r.get("home_team_name") or "").strip(),
                "away": (r.get("away_team_name") or "").strip(),
                "verify": (r.get("fixture_verify_status") or "").strip(),
                "ref": (r.get("fixture_ref") or "").strip(),
            }
    return out


def legs_from_ocr_doc(doc: dict[str, Any], *, play_type: str, source_file: str = "") -> list[SpLeg]:
    legs: list[SpLeg] = []
    for m in doc.get("matches") or []:
        no = str(m.get("jc_match_no") or "").strip()
        home = str(m.get("home") or "").strip()
        away = str(m.get("away") or "").strip()
        odds = m.get("odds") or {}
        for k, v in odds.items():
            try:
                od = float(v)
            except (TypeError, ValueError):
                continue
            if od <= 1.0:
                continue
            legs.append(
                SpLeg(
                    jc_match_no=no,
                    home=home,
                    away=away,
                    play_type=play_type,
                    selection_key=str(k),
                    odds_decimal=od,
                    source_file=source_file,
                )
            )
    return legs


def merge_sp_pack(
    *,
    bundle: Path,
    legs: Iterable[SpLeg],
    collected_at: Optional[str] = None,
    source_name: str = "jingcai:user_screenshot_sp",
    dry_run: bool = False,
) -> SpPackReport:
    fixtures = load_verified_fixtures(bundle)
    report = SpPackReport()
    allowed_keys = PLAY_KEYS
    collected = collected_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    extras_seen: set[str] = set()
    conflicts_seen: set[str] = set()

    accepted: list[SpLeg] = []
    for leg in legs:
        fix = fixtures.get(leg.jc_match_no)
        if fix is None:
            extra = f"{leg.jc_match_no} {leg.home}vs{leg.away} ({leg.play_type})"
            if extra not in extras_seen:
                extras_seen.add(extra)
                report.extras_not_in_bundle.append(extra)
                report.rejected_unknown.append(extra)
            continue
        if not teams_match(leg.home, leg.away, fix["home"], fix["away"]):
            cmsg = (
                f"{leg.jc_match_no} shot={leg.home}vs{leg.away} verified={fix['home']}vs{fix['away']} "
                f"play={leg.play_type} — 拒收，不覆盖 VERIFIED"
            )
            if cmsg not in conflicts_seen:
                conflicts_seen.add(cmsg)
                report.rejected_conflict.append(cmsg)
            continue
        keys = allowed_keys.get(leg.play_type)
        if keys is None or leg.selection_key not in keys:
            report.rejected_bad_key.append(
                f"{leg.jc_match_no} {leg.play_type}:{leg.selection_key}"
            )
            continue
        accepted.append(leg)

    report.extras_not_in_bundle = sorted(set(report.extras_not_in_bundle))
    matched_nos = {l.jc_match_no for l in accepted}
    report.missing_in_shots = sorted(n for n in fixtures if n not in matched_nos)

    by_play: dict[str, set[str]] = {}
    for leg in accepted:
        by_play.setdefault(leg.play_type, set()).add(leg.jc_match_no)
    report.by_play = {k: sorted(v) for k, v in sorted(by_play.items())}
    report.imported = sorted({l.jc_match_no for l in accepted})

    if dry_run:
        report.odds_rows_added = len(accepted)
        return report

    odds_path = bundle / "odds_jc_sp.csv"
    existing: list[dict[str, str]] = []
    fields = [
        "external_match_key",
        "market_type",
        "play_type",
        "selection_key",
        "odds_decimal",
        "handicap_line",
        "source_name",
        "collected_at",
        "data_tier",
        "data_status",
    ]
    if odds_path.is_file():
        with odds_path.open(encoding="utf-8-sig") as fh:
            existing = list(csv.DictReader(fh))

    # Drop previous rows for same play_types we are refreshing on accepted matches
    refresh_plays = {l.play_type for l in accepted}
    refresh_nos = {l.jc_match_no for l in accepted}
    kept: list[dict[str, str]] = []
    for row in existing:
        key = row.get("external_match_key") or ""
        no = key.split("_", 1)[-1] if "_" in key else key
        if no in refresh_nos and row.get("play_type") in refresh_plays:
            continue
        kept.append(row)

    issue_prefix = "jc261205"
    # infer prefix from matches.csv
    matches_path = bundle / "matches.csv"
    if matches_path.is_file():
        with matches_path.open(encoding="utf-8-sig") as fh:
            first = next(csv.DictReader(fh), None)
            if first and first.get("external_match_key"):
                em = first["external_match_key"]
                if "_" in em:
                    issue_prefix = em.rsplit("_", 1)[0]

    new_rows: list[dict[str, str]] = []
    for leg in accepted:
        new_rows.append(
            {
                "external_match_key": f"{issue_prefix}_{leg.jc_match_no}",
                "market_type": "jc_sp",
                "play_type": leg.play_type,
                "selection_key": leg.selection_key,
                "odds_decimal": f"{leg.odds_decimal:.2f}".rstrip("0").rstrip(".")
                if leg.odds_decimal != int(leg.odds_decimal)
                else str(int(leg.odds_decimal))
                if float(leg.odds_decimal).is_integer()
                else f"{leg.odds_decimal}",
                "handicap_line": "",
                "source_name": source_name,
                "collected_at": collected,
                "data_tier": "manual",
                "data_status": "ok",
            }
        )
    # normalize odds formatting simply
    for r in new_rows:
        r["odds_decimal"] = f"{float(r['odds_decimal']):g}"

    out_rows = kept + new_rows
    with odds_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(out_rows)
    report.odds_rows_added = len(new_rows)
    return report


def write_report_files(bundle: Path, report: SpPackReport, meta: dict[str, Any]) -> Path:
    out_dir = bundle / "source" / "sp_import"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "conflicts.json"
    path.write_text(
        json.dumps({"meta": meta, "report": report.as_dict()}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path
