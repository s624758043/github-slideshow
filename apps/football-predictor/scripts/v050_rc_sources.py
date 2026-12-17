#!/usr/bin/env python3
"""Local, one-shot source evidence CLI; no forecasts, ledger or scheduler."""

import argparse
import sys
from pathlib import Path

from app.application import rc050_jleague_cards as jleague
from app.application import rc050_source_bridge as bridge
from app.application import rc050_source_evidence as evidence

ROOT = Path(__file__).resolve().parents[1]


def _receipt(parser, *, optional=False, default_id=None):
    parser.add_argument("--inbox", required=not optional, type=Path)
    parser.add_argument("--receipt-id", required=not optional and default_id is None, default=default_id)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    registry = commands.add_parser("registry", help="validate and show the non-authorizing candidate register")
    registry.add_argument("--registry", type=Path, default=ROOT / "configs/sources/v050-rc-sources.v1.json")
    capture = commands.add_parser("capture-jleague", help="inspect up to eight public official card IDs once")
    capture.add_argument("match_card_ids", nargs="+")
    _receipt(capture, optional=True)
    capture.add_argument("--retention-reference", help="existing rights/authorization reference; omit to keep no body")
    inspect = commands.add_parser("inspect-jleague", help="calculate retained score-version first observations")
    inspect.add_argument("manifests", nargs="+", type=Path)
    inspect.add_argument("--allow-synthetic", action="store_true")
    check = commands.add_parser("verify", help="verify manifest, original bytes and optionally normalized linkage")
    check.add_argument("manifest", type=Path)
    check.add_argument("--expected-manifest-sha256")
    check.add_argument("--allow-synthetic", action="store_true")
    check.add_argument("--linked", action="store_true")
    pack = commands.add_parser("pack-windows", help="Windows only: package original, already-captured files")
    pack.add_argument("index", type=Path)
    pack.add_argument("--retention-reference", required=True)
    _receipt(pack)
    accept = commands.add_parser("accept-windows", help="offline: verify and accept a staged Windows evidence receipt")
    accept.add_argument("manifest", type=Path)
    accept.add_argument("--expected-manifest-sha256", required=True)
    _receipt(accept)
    demo = commands.add_parser("smoke", help="emit and verify a synthetic evidence plus normalized receipt")
    _receipt(demo, default_id="synthetic-source-smoke")
    args = cli.parse_args(argv)
    try:
        if args.command == "registry":
            result = evidence.load_registry(args.registry)
        elif args.command == "capture-jleague":
            result = jleague.probe(args.match_card_ids, inbox=args.inbox, receipt_id=args.receipt_id,
                                   retention_reference=args.retention_reference)
        elif args.command == "inspect-jleague":
            result = jleague.inspect(args.manifests, allow_synthetic=args.allow_synthetic)
        elif args.command == "verify":
            options = {"expected_manifest_sha256": args.expected_manifest_sha256, "allow_synthetic": args.allow_synthetic}
            if args.linked:
                result = bridge.verify_linked(args.manifest, **options)
            else:
                verified = evidence.verify(args.manifest, **options)
                result = {"manifest_sha256": verified.manifest_sha256, "captures": len(verified.manifest["captures"]),
                          "raw_objects": len(verified.blobs), "source_name": verified.manifest["source_name"]}
        elif args.command in {"pack-windows", "accept-windows"}:
            if args.command == "pack-windows":
                manifest = evidence.pack_windows(args.index, args.inbox, args.receipt_id,
                                                 retention_reference=args.retention_reference)
                digest = evidence.sha256(manifest.read_bytes())
            else:
                manifest = evidence.accept_windows(args.manifest, args.inbox, args.receipt_id,
                                                   expected_manifest_sha256=args.expected_manifest_sha256)
                digest = args.expected_manifest_sha256
            result = {"manifest": str(manifest), "manifest_sha256": digest}
        else:
            manifest = bridge.smoke(args.inbox, args.receipt_id)
            result = {"manifest": str(manifest), **bridge.verify_linked(manifest, allow_synthetic=True)}
        print(evidence.json_bytes(result).decode(), end="")
        return 0
    except (ValueError, KeyError, TypeError, OSError) as exc:
        print(evidence.json_bytes({"error": str(exc)}).decode(), end="", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
