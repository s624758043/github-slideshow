"""把竞彩赛日源表转换成可导入的 bundle（matches / odds_jc_sp / external_lambdas / league_ht_priors）。

用法：
  python3 scripts/build_jingcai_bundle.py data/imports/live/jc_261205 \
      --collected-at 2026-12-05T02:45:00Z

源目录 <bundle>/source/ 需要：
  fixtures.csv          必需。每行一场：编号、联赛、北京时间开球、主客队、SP、核验状态与核验引用
  lambdas.csv           可选。外部冻结 λ；按编号 + 中文主客队名对齐，对不上即拒收
  league_ht_priors.csv  可选。联赛半场进球占比汇总（只含合计数）

赔率来源默认跟 --source-name。一行可以另给 odds_source_name / odds_collected_at，
用来把转载价标成「转载」而不改赛程来源。第二套胜平负放 sp2_H/D/A，来源默认「原来源:第二套」。

规则：
  - fixture_verify_status 必须是 VERIFIED_SCREENSHOT / VERIFIED_OFFICIAL，且 fixture_ref 非空，否则不导入
  - 同一期同一编号出现不同对阵 → 两行都拒收（CONFLICT），需人工处理
  - 同一期同一编号同一对阵重复 → 只保留最后一行
"""

from __future__ import annotations

import argparse
import csv
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

VERIFIED = {"VERIFIED_SCREENSHOT", "VERIFIED_OFFICIAL"}
BJ = timezone(timedelta(hours=8))
REQUIRED = (
    "issue",
    "jc_match_no",
    "league_code",
    "kickoff_beijing",
    "home_team_key",
    "away_team_key",
    "home_cn",
    "away_cn",
    "fixture_verify_status",
    "fixture_ref",
)


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig") as fh:
        return [{k: (v or "").strip() for k, v in r.items()} for r in csv.DictReader(fh)]


def _write(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def _utc(beijing: str) -> str:
    dt = datetime.strptime(beijing, "%Y-%m-%d %H:%M").replace(tzinfo=BJ)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build(
    bundle: Path,
    collected_at: str,
    source_name: str,
    odds_source_name: str | None = None,
) -> dict[str, list[str]]:
    src = bundle / "source"
    report: dict[str, list[str]] = {"imported": [], "skipped": [], "conflict": [], "lambda_rejected": []}
    rows = _read(src / "fixtures.csv")
    if rows:
        missing = [c for c in REQUIRED if c not in rows[0]]
        if missing:
            raise SystemExit(f"fixtures.csv 缺列: {missing}")

    by_no: dict[tuple[str, str], list[dict[str, str]]] = {}
    for r in rows:
        status = r["fixture_verify_status"].upper()
        if status not in VERIFIED or not r["fixture_ref"]:
            report["skipped"].append(f"{r['jc_match_no']} {r['home_cn']}-{r['away_cn']}: {status or '未核验'}")
            continue
        by_no.setdefault((r["issue"], r["jc_match_no"]), []).append(r)

    fixtures: list[dict[str, str]] = []
    for (issue, no), group in by_no.items():
        pairs = {(g["home_team_key"], g["away_team_key"]) for g in group}
        if len(pairs) > 1:
            report["conflict"].append(f"{issue} {no}: {sorted(pairs)}")
            continue
        fixtures.append(group[-1])

    matches, odds = [], []
    for r in fixtures:
        key = f"jc{r['issue']}_{r['jc_match_no']}"
        line = r.get("handicap_line") or ""
        matches.append(
            {
                "external_match_key": key,
                "jc_match_no": r["jc_match_no"],
                "kickoff_at": _utc(r["kickoff_beijing"]),
                "home_team_key": r["home_team_key"],
                "away_team_key": r["away_team_key"],
                "home_team_name": r["home_cn"],
                "away_team_name": r["away_cn"],
                "league_code": r["league_code"],
                "season_name": r.get("season_name") or "2026/27",
                "handicap_line": line,
                "source_name": source_name,
                "source_url": r["fixture_ref"],
                "collected_at": collected_at,
                "data_tier": "manual",
                "data_status": "ok",
                "fixture_ref": r["fixture_ref"],
                "fixture_verify_status": r["fixture_verify_status"].upper(),
            }
        )
        row_odds_source = r.get("odds_source_name") or odds_source_name or source_name
        row_odds_collected = r.get("odds_collected_at") or collected_at
        for play, prefix, hline in (("1x2", "sp_", ""), ("handicap", "hc_", line)):
            for sel in ("H", "D", "A"):
                val = r.get(f"{prefix}{sel}")
                if not val:
                    continue
                odds.append(
                    {
                        "external_match_key": key,
                        "market_type": "jc_sp",
                        "play_type": play,
                        "selection_key": sel,
                        "odds_decimal": val,
                        "handicap_line": hline,
                        "source_name": row_odds_source,
                        "collected_at": row_odds_collected,
                        "data_tier": "manual",
                        "data_status": "ok",
                    }
                )
        second = [r.get(f"sp2_{sel}") for sel in ("H", "D", "A")]
        if any(second):
            second_source = r.get("odds_source_name_2") or f"{row_odds_source}:第二套"
            for sel, val in zip(("H", "D", "A"), second):
                if not val:
                    continue
                odds.append(
                    {
                        "external_match_key": key,
                        "market_type": "jc_sp",
                        "play_type": "1x2",
                        "selection_key": sel,
                        "odds_decimal": val,
                        "handicap_line": "",
                        "source_name": second_source,
                        "collected_at": row_odds_collected,
                        "data_tier": "manual",
                        "data_status": "ok",
                    }
                )
        report["imported"].append(f"{r['jc_match_no']} {r['home_cn']}-{r['away_cn']}")

    _write(bundle / "matches.csv", matches, list(matches[0].keys()) if matches else ["external_match_key"])
    _write(bundle / "odds_jc_sp.csv", odds, list(odds[0].keys()) if odds else ["external_match_key"])

    lam_path = src / "lambdas.csv"
    if lam_path.exists():
        by_fixture = {r["jc_match_no"]: r for r in fixtures}
        lams = []
        for lr in _read(lam_path):
            fx = by_fixture.get(lr["jc_match_no"])
            if fx is None or (fx["home_cn"], fx["away_cn"]) != (lr["home_cn"], lr["away_cn"]):
                report["lambda_rejected"].append(
                    f"{lr['jc_match_no']} {lr['home_cn']}-{lr['away_cn']}: 与核验赛程对阵不符"
                )
                continue
            lams.append(
                {
                    "external_match_key": f"jc{fx['issue']}_{fx['jc_match_no']}",
                    "model_tag": lr["model_tag"],
                    "lambda_home": lr["lambda_home"],
                    "lambda_away": lr["lambda_away"],
                    "source_name": lr["source_name"],
                    "collected_at": lr["collected_at"],
                    "data_tier": "manual",
                    "data_status": "ok",
                    "note": lr.get("note", ""),
                }
            )
        if lams:
            _write(bundle / "external_lambdas.csv", lams, list(lams[0].keys()))

    ht = src / "league_ht_priors.csv"
    if ht.exists():
        shutil.copyfile(ht, bundle / "league_ht_priors.csv")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bundle", type=Path)
    ap.add_argument("--collected-at", required=True, help="SP/赛程采集时间（UTC ISO，如 2026-12-05T02:45:00Z）")
    ap.add_argument("--source-name", default="jingcai:user_screenshot")
    ap.add_argument(
        "--odds-source-name",
        default=None,
        help="赔率来源。默认与 --source-name 相同。转载价传「转载」，不写进 λ",
    )
    args = ap.parse_args(argv)
    rep = build(args.bundle, args.collected_at, args.source_name, args.odds_source_name)
    for k, v in rep.items():
        print(f"{k}: {len(v)}")
        for line in v:
            print(f"  - {line}")
    return 1 if rep["conflict"] else 0


if __name__ == "__main__":
    sys.exit(main())
