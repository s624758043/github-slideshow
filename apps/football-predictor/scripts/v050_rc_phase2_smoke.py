"""Synthetic-only Phase 2 exercise with the real registered thresholds."""

import argparse
import csv
import io
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.application import rc050_phase2 as phase2
from app.application import rc050_phase2_storage as storage
from app.application import rc050_source_evidence as upstream
from app.application.rc050_inputs import IDENTITY, MATCH_CONTEXT, clock, digest, iso

SOURCE = "synthetic_phase2"
COUNTRY = "SYNTHETIC"
LEAGUES = tuple(f"L{i}" for i in range(1, 9))
LOCK_AT = datetime(2026, 12, 17, 2, tzinfo=timezone.utc)


def fixture(league, tag, kickoff):
    return {"country": COUNTRY, "league_id": league, "season_id": "S2026",
            "source_name": SOURCE, "source_match_id": tag, "home_team_id": "H01",
            "away_team_id": "A02", "kickoff_at": iso(kickoff),
            "match_date": kickoff.date().isoformat(), "match_timezone": "UTC", "status": "SCHEDULED"}


def result(match, ft, ht, *, known_at=None):
    end = datetime.fromisoformat(match["kickoff_at"]) + timedelta(hours=2)
    return {**match, "status": "FINAL_90", "completed_at": iso(end),
            "available_at": iso(known_at or end + timedelta(minutes=5)),
            "ft_home": ft[0], "ft_away": ft[1], "ht_home": ht[0], "ht_away": ht[1]}


def stage(landing, trust, name, captured, **roles):
    """Write a synthetic receipt with a separately delivered checksum."""
    pack = landing / SOURCE / name
    captures, bundles = [], {}
    for role, rows in roles.items():
        raw = storage.json_bytes({"label": "SYNTHETIC, NOT OFFICIAL", "rows": rows})
        sha = digest(raw)
        capture = {"file": f"raw/{sha}", "sha256": sha, "size_bytes": len(raw), "source_name": SOURCE,
                   "source_url": f"https://synthetic.invalid/{name}/{role}", "collected_at": iso(captured),
                   "capture_method": "synthetic"}
        captures.append(capture)
        storage.atomic_bytes(pack / "evidence" / capture["file"], raw)
        storage.atomic_bytes(pack / role / capture["file"], raw)
        cols = [*IDENTITY, *MATCH_CONTEXT, "source_sha256", "status"]
        if role != "fixtures":
            cols += ["available_at", "completed_at", "ft_home", "ft_away", "ht_home", "ht_away"]
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, cols)
        writer.writeheader()
        writer.writerows({**row, "source_sha256": sha} for row in rows)
        table = stream.getvalue().encode()
        storage.atomic_bytes(pack / role / "normalized.csv", table)
        bundle = {"schema": "rc050-local-v1", "mode": "synthetic",
                  "kind": "fixtures" if role == "fixtures" else "results",
                  "artifacts": [capture], "table": {"file": "normalized.csv", "sha256": digest(table)}}
        storage.put_json(pack / role / "manifest.json", bundle)
        bundles[role] = storage.obj_sha(bundle)
    evidence = {"schema": "rc050-evidence-v1", "source_name": SOURCE,
                "retention_reference": "synthetic-smoke-only", "captures": captures}
    storage.put_json(pack / "evidence" / "manifest.json", evidence)
    receipt = {"schema": "rc050-phase2-transfer-v1", "receipt_id": name, "source_name": SOURCE,
               "evidence_manifest_sha256": storage.obj_sha(evidence), "bundles": bundles}
    storage.put_json(trust / f"{name}.json", receipt)
    return pack


def setup(root, *, leagues=LEAGUES):
    run, landing, trust = (root / name for name in ("run", "landing", "independent-trust"))
    for path in (run, landing, trust):
        path.mkdir()
    storage.init_storage(run, mode="synthetic", storage_id="synthetic-phase2-smoke")
    qualified = {(COUNTRY, league, SOURCE): {"status": "synthetic_only", "hosts": []} for league in leagues}
    lock = phase2.anchor(run, qualified=qualified, mode="synthetic", authorization="synthetic-only",
                         runtime=storage.runtime_manifest(), now=LOCK_AT)
    return run, landing, trust, qualified, lock


def smoke(root):
    run, landing, trust, qualified, lock = setup(root)
    first_issue, second_issue = (LOCK_AT + timedelta(days=d) for d in (1, 64))
    all_targets = []
    for wave, issue in enumerate((first_issue, second_issue), start=1):
        targets = [fixture(LEAGUES[i % len(LEAGUES)], f"wave{wave}-{i:03}", issue + timedelta(hours=2))
                   for i in range(250)]
        all_targets.extend(targets)
        history = [result(fixture(league, f"wave{wave}-history-{i}", issue - timedelta(days=i+1)),
                          (2, i % 2), (1, 0)) for league in LEAGUES for i in range(31)]
        stage(landing, trust, f"stage{wave}-fixtures", issue - timedelta(minutes=2),
              fixtures=targets, history=history)
        phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=issue)
        phase2.fixtures(run)
        assert phase2.predict(run, lock, lambda: issue, qualified)["counts"]["frozen"] == 250
        assert phase2.predict(run, lock, lambda: issue, qualified)["counts"]["already_frozen"] >= 250
        post = issue + timedelta(hours=6)
        labels = [result(f, (21, 0) if wave == 2 and i < 3 else (2, 1), (None, None))
                  for i, f in enumerate(targets)]
        stage(landing, trust, f"stage{wave}-results", post, results=labels)
        phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=post)
        phase2.results(run, lock, lambda: post, qualified)

    middle = phase2.evaluate(run, lock, qualified)
    assert {name: line["status"] for name, line in middle["lines"].items()} == {
        "hda": "EVALUATED", "htft": "COLLECTING", "score": "COLLECTING", "totals": "EVALUATED"}
    assert middle["lines"]["score"]["observed"]["matches"] == 497
    assert middle["lines"]["htft"]["observed"]["matches"] == 0
    assert "metrics" not in middle["lines"]["htft"]
    late = post + timedelta(days=1)
    stage(landing, trust, "stage3-label-versions", late, results=[
        result(f, (2, 1), (1, 0), known_at=late - timedelta(minutes=5)) for f in all_targets[:304]
    ])
    before_idx = {p.name: digest(p.read_bytes()) for p in (run / "predictions/index").glob("*.json")}
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=late)
    assert phase2.results(run, lock, lambda: late, qualified)["counts"]["sealed_htft"] == 1
    final = phase2.evaluate(run, lock, qualified)
    assert final["lines"]["hda"] == middle["lines"]["hda"]
    assert final["lines"]["totals"] == middle["lines"]["totals"]
    assert before_idx == {p.name: digest(p.read_bytes()) for p in (run / "predictions/index").glob("*.json")}
    assert final == phase2.evaluate(run, lock, qualified) and final["formal_sample_count"] == 0
    return {"mode": "SYNTHETIC ONLY", "formal_sample_count": 0, "pre_late": {
        key: {"status": v["status"], "observed": v["observed"]} for key, v in middle["lines"].items()},
        "final": {key: {"status": v["status"], "observed": v["observed"]} for key, v in final["lines"].items()}}


def smoke_source_receipt(root, manifest, expected_sha):
    """Consume the independent source CLI's complete synthetic receipt in a real intake run."""
    manifest = manifest.resolve(strict=True)
    if manifest.parent.name != "evidence" or manifest.parent.parent.parent.name != upstream.JLEAGUE:
        raise ValueError("USE_SYNTHETIC_SOURCE_CLI_RECEIPT_LAYOUT")
    verified = upstream.verify(manifest, expected_manifest_sha256=expected_sha, allow_synthetic=True)
    if any(row["capture_method"] != upstream.SYNTHETIC_METHOD for row in verified.manifest["captures"]):
        raise ValueError("SOURCE_SMOKE_ONLY_ACCEPTS_SYNTHETIC_CAPTURES")
    captures = [clock(row["collected_at"]) for row in verified.manifest["captures"]]
    latest = max(captures) + timedelta(minutes=1)
    pack = manifest.parent.parent
    landing = pack.parent.parent
    run, trust = root / "synthetic-run", root / "synthetic-trusted-sideband"
    run.mkdir()
    trust.mkdir()
    storage.init_storage(run, mode="synthetic", storage_id="source-cli-demo")
    qualified = {("SYNTHETIC", "test", upstream.JLEAGUE): {"status": "synthetic_only", "hosts": []}}
    lock = phase2.anchor(run, qualified=qualified, mode="synthetic", authorization="synthetic-cli-only",
                         runtime=storage.runtime_manifest(), now=min(captures) - timedelta(days=1))
    # This sideband is only a smoke adapter; formal transfer approvals must
    # independently pin each normalized bundle as well as the raw manifest.
    bundles = {role: digest((pack / role / "manifest.json").read_bytes())
               for role in ("fixtures", "history", "results")}
    receipt = {"schema": "rc050-phase2-transfer-v1", "receipt_id": pack.name,
               "source_name": upstream.JLEAGUE, "evidence_manifest_sha256": expected_sha, "bundles": bundles}
    storage.put_json(trust / f"{pack.name}.json", receipt)
    transfer = phase2.sync(run, landing, trust, lock=lock, qualified=qualified, now=latest)
    inputs = phase2.fixtures(run)
    assert inputs["fixtures"] == 1 and inputs["history"] == 1 and inputs["rejected"] == 0
    prediction = phase2.predict(run, lock, lambda: latest, qualified)
    assert prediction["counts"] == {"missed_no_backfill": 1}
    phase2.results(run, lock, lambda: latest, qualified)
    actual = storage.load_json(run / "settlements/batches" / f"{pack.name}.json")
    assert not actual["actuals"] and actual["rejected"][0]["reason"] == "NO_FROZEN_PREDICTION"
    report = phase2.evaluate(run, lock, qualified)
    assert all(line["status"] == "COLLECTING" for line in report["lines"].values())
    return {"mode": "SYNTHETIC SOURCE CLI ONLY", "manifest_sha256": expected_sha,
            "transfer": transfer, "normalized_inputs": inputs, "prediction": prediction,
            "target_result_status": actual["rejected"][0]["reason"],
            "formal_sample_count": report["formal_sample_count"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-manifest", type=Path, help="independent source CLI's synthetic manifest")
    parser.add_argument("--expected-manifest-sha256")
    args = parser.parse_args()
    if bool(args.source_manifest) != bool(args.expected_manifest_sha256):
        parser.error("--source-manifest and --expected-manifest-sha256 must be supplied together")
    with tempfile.TemporaryDirectory(prefix="rc050-phase2-synthetic-") as directory:
        root = Path(directory)
        outcome = (smoke_source_receipt(root, args.source_manifest, args.expected_manifest_sha256)
                   if args.source_manifest else smoke(root))
        print(storage.json_bytes(outcome).decode())
