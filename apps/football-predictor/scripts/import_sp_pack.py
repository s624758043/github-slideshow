#!/usr/bin/env python3
"""Merge screenshot / CSV SP packs into a verified live bundle with team checks.

Examples:
  PYTHONPATH=backend python3 scripts/import_sp_pack.py \\
      --bundle data/imports/live/jc_261205 \\
      --ocr-json data/imports/live/jc_261205/source/sp_import/ocr_correct_score.json \\
      --play-type correct_score

  PYTHONPATH=backend python3 scripts/import_sp_pack.py \\
      --bundle data/imports/live/jc_261205 \\
      --ocr-dir data/imports/live/jc_261205/source/sp_import

Cloud agents should not VPN scrape sporttery; drop files on disk (Windows collector)
then run this script / POST /api/import/sp-pack.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.application.sp_pack_import import (  # noqa: E402
    legs_from_ocr_doc,
    merge_sp_pack,
    write_report_files,
)


def main() -> int:
    ap = argparse.ArgumentParser(description="Import JC play SP pack with fixture checks")
    ap.add_argument("--bundle", type=Path, required=True, help="Verified bundle dir")
    ap.add_argument("--ocr-json", type=Path, action="append", default=[], help="One OCR JSON")
    ap.add_argument("--ocr-dir", type=Path, help="Dir with ocr_*.json files")
    ap.add_argument("--play-type", help="Override play_type for --ocr-json")
    ap.add_argument("--collected-at", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--source-name", default="jingcai:user_screenshot_sp")
    args = ap.parse_args()

    docs: list[tuple[str, dict]] = []
    for p in args.ocr_json:
        doc = json.loads(p.read_text(encoding="utf-8"))
        play = args.play_type or doc.get("play_type")
        if not play:
            raise SystemExit(f"{p} missing play_type")
        docs.append((play, doc))
    if args.ocr_dir:
        for p in sorted(args.ocr_dir.glob("ocr_*.json")):
            doc = json.loads(p.read_text(encoding="utf-8"))
            play = doc.get("play_type")
            if not play:
                # infer from filename
                name = p.stem.replace("ocr_", "")
                play = name
            docs.append((play, doc))
    if not docs:
        raise SystemExit("provide --ocr-json and/or --ocr-dir")

    legs = []
    for play, doc in docs:
        legs.extend(legs_from_ocr_doc(doc, play_type=play, source_file=play))

    report = merge_sp_pack(
        bundle=args.bundle,
        legs=legs,
        collected_at=args.collected_at,
        source_name=args.source_name,
        dry_run=args.dry_run,
    )
    out = write_report_files(
        args.bundle,
        report,
        {"dry_run": args.dry_run, "docs": [str(p) for p, _ in zip(args.ocr_json, docs)]},
    )
    print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    print(f"report={out}", file=sys.stderr)
    # non-zero if nothing imported
    return 0 if report.imported else 2


if __name__ == "__main__":
    raise SystemExit(main())
