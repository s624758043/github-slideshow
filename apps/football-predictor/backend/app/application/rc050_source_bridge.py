"""Compatibility checks and an explicitly synthetic RC receipt example."""

import csv
import io
from datetime import datetime, timezone
from pathlib import Path

from . import rc050_inputs, rc050_jleague_cards, rc050_source_evidence as evidence

BRANCHES = {"fixtures": "fixtures", "history": "results", "results": "results"}


def verify_linked(manifest: Path, *, expected_manifest_sha256=None, allow_synthetic=False, authorized_sources=None):
    """Validate optional bundle linkage; this does not certify publisher claims."""
    manifest = Path(manifest)
    if manifest.parent.name != "evidence":
        raise ValueError("EVIDENCE_LAYOUT_INVALID")
    receipt = manifest.parent.parent
    verified = evidence.verify(manifest, expected_manifest_sha256=expected_manifest_sha256,
                               allow_synthetic=allow_synthetic)
    source = verified.manifest["source_name"]
    mode = "synthetic" if verified.manifest["captures"][0]["capture_method"] == evidence.SYNTHETIC_METHOD else "formal"
    expected = {(c["sha256"], c["source_name"], c["source_url"], evidence.utc(c["collected_at"]), c["capture_method"])
                for c in verified.manifest["captures"]}
    counts = {}
    for subdir, kind in BRANCHES.items():
        bundle = receipt / subdir / "manifest.json"
        if bundle.parent.is_symlink() or bundle.is_symlink():
            raise ValueError("NORMALIZED_BUNDLE_PATH_INVALID")
        if not bundle.exists():
            continue
        doc = evidence.load_json(evidence._read(bundle, evidence.MAX_MANIFEST))
        for item in doc["artifacts"]:
            key = (item["sha256"], item["source_name"], item["source_url"], evidence.utc(item["collected_at"]),
                   item.get("capture_method"))
            if key not in expected:
                raise ValueError("NORMALIZED_ARTIFACT_NOT_LINKED_TO_RECEIPT")
        # A candidate or receipt cannot supply its own formal authorization map.
        if doc["mode"] != mode:
            raise ValueError("NORMALIZED_MODE_MISMATCH")
        if mode == "formal" and authorized_sources is None:
            raise ValueError("FORMAL_NORMALIZED_VALIDATION_REQUIRES_RUNNER_SOURCE_MAP")
        accepted, rejected, _ = rc050_inputs.read_bundle(bundle, mode=mode, kind=kind,
            now=datetime.now(timezone.utc), sources=authorized_sources or {})
        if rejected or (not accepted and doc["artifacts"]):
            raise ValueError("NORMALIZED_BUNDLE_REJECTED")
        if kind == "results" and any(row["ht_failure_reason"] is not None for row in accepted):
            raise ValueError("SOURCE_RESULTS_REQUIRE_VERIFIED_HT")
        counts[subdir] = len(accepted)
    return {"manifest_sha256": verified.manifest_sha256, "normalized_rows": counts, "mode": mode,
            "formal_authorization": False}


def smoke(inbox: Path, receipt_id="synthetic-source-smoke") -> Path:
    """Generate fictional data only; the manifest is rejected outside synthetic mode."""
    common = {"country": "SYNTHETIC", "league_id": "test", "season_id": "2099-fixture-demo",
              "source_name": evidence.JLEAGUE, "home_team_id": "synthetic-home", "away_team_id": "synthetic-away",
              "match_timezone": "Asia/Tokyo"}
    pre = {**common, "source_match_id": "9876543210", "match_date": "2025-01-03",
           "kickoff_at": "2025-01-03T08:00:00+00:00", "status": "SCHEDULED"}
    final = {**common, "source_match_id": "9876543210", "match_date": "2025-01-03",
             "kickoff_at": "2025-01-03T08:00:00+00:00", "status": "FINAL_90",
             "completed_at": "2025-01-03T09:52:00+00:00", "available_at": "2025-01-03T09:53:00+00:00",
             "ht_home": 0, "ht_away": 0, "ft_home": 2, "ft_away": 1}
    old = {**final, "source_match_id": "9876543211", "match_date": "2025-01-02",
           "kickoff_at": "2025-01-02T08:00:00+00:00", "completed_at": "2025-01-02T09:55:00+00:00",
           "available_at": "2025-01-02T09:56:00+00:00"}
    rows = (("fixtures", pre, "2025-01-03T07:50:00+00:00"),
            ("history", old, "2025-01-02T09:56:00+00:00"),
            ("results", final, "2025-01-03T09:53:00+00:00"))
    bundle = evidence.build(evidence.JLEAGUE, "synthetic-local-fixture-no-upstream-data",
        [(rc050_jleague_cards.CARD_BASE + row["source_match_id"], stamp, evidence.SYNTHETIC_METHOD,
          evidence.json_bytes({"synthetic": True, **row})) for _, row, stamp in rows], allow_synthetic=True)

    def populate(stage):
        for (partition, row, _), artifact in zip(rows, bundle.manifest["captures"], strict=True):
            root = stage / partition
            (root / "raw").mkdir(parents=True)
            (root / artifact["file"]).write_bytes(bundle.blobs[artifact["sha256"]])
            row = {**row, "source_sha256": artifact["sha256"]}
            csv_stream = io.StringIO(newline="")
            writer = csv.DictWriter(csv_stream, fieldnames=list(row))
            writer.writeheader()
            writer.writerow(row)
            table = csv_stream.getvalue().encode()
            (root / "rows.csv").write_bytes(table)
            (root / "manifest.json").write_bytes(evidence.json_bytes(
                {"schema": "rc050-local-v1", "mode": "synthetic", "kind": BRANCHES[partition],
                 "table": {"file": "rows.csv", "sha256": evidence.sha256(table)}, "artifacts": [artifact]}))

    return evidence.publish(inbox, receipt_id, bundle, populate=populate)
