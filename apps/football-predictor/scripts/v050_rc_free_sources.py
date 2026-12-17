"""Read local free-source files and print candidate quality. No network and no qualification."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.application import rc050_free_sources as sources


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("describe", "openfootball", "openligadb", "open-matchday"))
    parser.add_argument("path", nargs="?", type=Path)
    parser.add_argument("--league-id")
    parser.add_argument("--country")
    parser.add_argument("--season-id")
    parser.add_argument("--source-url", default="local-file")
    args = parser.parse_args(argv)
    if args.command == "describe":
        result = [sources.describe_openfootball(), sources.describe_openligadb(),
                  sources.describe_open_matchday(), sources.describe_jleague_official()]
    elif args.command == "openfootball":
        result = sources.quality(sources.parse_openfootball(args.path.read_text(encoding="utf-8"),
                                                           source_url=args.source_url))
    elif args.command == "openligadb":
        result = sources.quality(sources.parse_openligadb(args.path.read_text(encoding="utf-8"),
                                                         source_url=args.source_url))
    else:
        result = sources.quality(sources.parse_open_matchday(
            args.path.read_text(encoding="utf-8"), source_url=args.source_url, league_id=args.league_id,
            country=args.country, season_id=args.season_id))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
