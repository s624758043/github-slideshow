"""Synthetic end-to-end evidence. No real source is approved here."""

from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta

import pytest

from app.application.rc051_provenance import (
    REAL_COLLECTION_ENABLED,
    SYNTHETIC_ONLY,
    ProvenanceError,
    ProvenanceStore,
    classify_evidence,
)


def _approve(store: ProvenanceStore, source_id: str = "synth") -> None:
    store.register_source(
        source_id=source_id,
        source_name=source_id,
        endpoint="synthetic://local",
        owner="synthetic-owner",
        license_name="internal-synthetic",
        license_evidence="synthetic evidence, not a vendor contract",
        license_version="0",
        allow_auto_collect=True,
        allow_persist=True,
        allow_training=True,
        allow_commercial=False,
        allow_redistribute=False,
    )
    with pytest.raises(ProvenanceError) as too_soon:
        store.approve(source_id, "owner", "2026-01-04T00:00:00+00:00", owner_approval=True)
    assert too_soon.value.status == "SOURCE_NOT_APPROVED"
    store.verify_license(
        source_id, "reviewer", "2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00"
    )
    assert store.sources[source_id].status == "SOURCE_LICENSE_VERIFIED"
    store.verify_time_evidence(source_id, "reviewer", "2026-01-03T00:00:00+00:00")
    assert store.sources[source_id].status == "SOURCE_TIME_EVIDENCE_VERIFIED"
    with pytest.raises(ProvenanceError) as missing:
        store.approve(source_id, "owner", "2026-01-04T00:00:00+00:00", owner_approval=False)
    assert missing.value.status == "OWNER_APPROVAL_REQUIRED"
    store.approve(source_id, "owner", "2026-01-04T00:00:00+00:00", owner_approval=True)


def _history(store: ProvenanceStore, count: int = 30) -> None:
    teams = ["t1", "t2", "t3", "t4"]
    start = date(2026, 1, 1)
    for index in range(count):
        day = start + timedelta(days=index)
        home = teams[index % 4]
        away = teams[(index + 1) % 4]
        parsed = {
            "competition_id": "SYN",
            "season_id": "2025/26",
            "source_match_id": f"h{index}",
            "home_team_id": home,
            "away_team_id": away,
            "match_date": day.isoformat(),
            "ft_home": index % 4,
            "ft_away": (index + 1) % 3,
            "ht_home": 0 if index % 2 == 0 else None,
            "ht_away": 0 if index % 2 == 0 else None,
            "completed_at": f"{day.isoformat()}T20:00:00+00:00",
            "source_published_at": f"{day.isoformat()}T20:30:00+00:00",
            "match_status": "finished",
        }
        raw = {"id": parsed["source_match_id"], "score": [parsed["ft_home"], parsed["ft_away"]]}
        kwargs = dict(
            source_id="synth",
            source_match_id=parsed["source_match_id"],
            resource=f"synthetic://{parsed['source_match_id']}",
            params={"page": 1},
            raw=raw,
            captured_at=f"{day.isoformat()}T21:00:00+00:00",
            http_status=200,
            headers={"content-type": "application/json"},
            parser_version="synthetic-1",
            parsed=parsed,
            dataset_kind=SYNTHETIC_ONLY,
        )
        first = store.capture(**kwargs)
        second = store.capture(**kwargs)
        assert second.snapshot_id == first.snapshot_id


def _target() -> dict:
    return {
        "source_id": "synth",
        "source_match_id": "target",
        "competition_id": "SYN",
        "season_id": "2025/26",
        "home_team_id": "t1",
        "away_team_id": "t2",
        "match_date": "2026-03-15",
        "scheduled_kickoff_at": "2026-03-15T12:00:00+00:00",
        "actual_kickoff_at": "2026-03-15T12:05:00+00:00",
    }


def test_unreviewed_sources_stay_pending_and_real_collection_stays_closed():
    store = ProvenanceStore()
    statuses = store.register_unreviewed()
    assert REAL_COLLECTION_ENABLED is False
    assert set(statuses) == {"SOURCE_PENDING"}
    refused = store.freeze(
        {
            "source_id": "jingcai",
            "source_match_id": "jc-1",
            "competition_id": "JC",
            "season_id": "2025/26",
            "home_team_id": "h",
            "away_team_id": "a",
            "match_date": "2026-03-15",
            "actual_kickoff_at": "2026-03-15T12:00:00+00:00",
        },
        prediction_frozen_at="2026-03-15T10:00:00+00:00",
        dataset_kind=SYNTHETIC_ONLY,
    )
    assert refused["forecast"]["prediction_status"] == "SOURCE_NOT_APPROVED"
    assert refused["forecast"]["poisson"]["one_x_two"] is None
    assert "jc-1" not in store.freezes
    _approve(store)
    with pytest.raises(ProvenanceError) as caught:
        store.capture(
            source_id="synth",
            source_match_id="x",
            resource="https://example.invalid",
            params={},
            raw={"real": True},
            captured_at="2026-03-01T00:00:00+00:00",
            http_status=200,
            headers={},
            parser_version="1",
            parsed={},
            dataset_kind="REAL",
        )
    assert caught.value.status == "REAL_COLLECTION_CLOSED"


def test_snapshots_append_and_a_changed_result_keeps_the_old_one():
    store = ProvenanceStore()
    _approve(store)
    _history(store, 1)
    assert len(store.snapshots) == 1
    parsed = dict(store.snapshots[0].parsed)
    parsed["ft_home"] = 9
    parsed["ht_home"] = None
    store.capture(
        source_id="synth",
        source_match_id="h0",
        resource="synthetic://h0",
        params={"page": 1},
        raw={"id": "h0", "score": [9, parsed["ft_away"]]},
        captured_at="2026-01-02T21:00:00+00:00",
        http_status=200,
        headers={},
        parser_version="synthetic-1",
        parsed=parsed,
        dataset_kind=SYNTHETIC_ONLY,
    )
    assert [item.parsed["ft_home"] for item in store.snapshots] == [0, 9]
    assert store.snapshots[0].raw_sha256 != store.snapshots[1].raw_sha256
    assert any(gap["field"] == "ht_home" and gap["source_match_id"] == "h0" for gap in store.gaps)


def test_naive_time_and_late_freeze_are_rejected():
    store = ProvenanceStore()
    _approve(store)
    with pytest.raises(ProvenanceError) as naive:
        store.capture(
            source_id="synth",
            source_match_id="h0",
            resource="synthetic://h0",
            params={},
            raw={"id": "h0"},
            captured_at="2026-01-01T21:00:00",
            http_status=200,
            headers={},
            parser_version="1",
            parsed={"source_match_id": "h0"},
            dataset_kind=SYNTHETIC_ONLY,
        )
    assert naive.value.status == "NAIVE_TIME"
    _history(store, 1)
    with pytest.raises(ProvenanceError) as late:
        store.freeze(
            _target(),
            prediction_frozen_at="2026-03-15T13:00:00+00:00",
            dataset_kind=SYNTHETIC_ONLY,
        )
    assert late.value.status == "FREEZE_NOT_BEFORE_KICKOFF"
    assert "target" not in store.freezes


def test_synthetic_loop_freezes_three_models_and_keeps_them_after_the_result():
    store = ProvenanceStore()
    _approve(store)
    _history(store)
    late = {
        "competition_id": "SYN",
        "season_id": "2025/26",
        "source_match_id": "late",
        "home_team_id": "t1",
        "away_team_id": "t3",
        "match_date": "2026-03-14",
        "ft_home": 5,
        "ft_away": 0,
        "completed_at": "2026-03-14T20:00:00+00:00",
        "match_status": "finished",
    }
    store.capture(
        source_id="synth",
        source_match_id="late",
        resource="synthetic://late",
        params={},
        raw=late,
        captured_at="2026-03-15T18:00:00+00:00",
        http_status=200,
        headers={},
        parser_version="synthetic-1",
        parsed=late,
        dataset_kind=SYNTHETIC_ONLY,
    )
    first = store.freeze(_target(), prediction_frozen_at="2026-03-15T10:00:00+00:00", dataset_kind=SYNTHETIC_ONLY)
    again = store.freeze(_target(), prediction_frozen_at="2026-03-15T11:00:00+00:00", dataset_kind=SYNTHETIC_ONLY)
    forecast = first["forecast"]
    assert forecast["prediction_status"] == "SUCCESS"
    assert forecast["poisson"]["one_x_two"] is not None
    assert forecast["dixon_coles"]["one_x_two"] is not None
    assert forecast["elo"]["baseline"]["k"] == 20
    assert set(forecast["elo"]["experiments"]) == {
        "shadow_elo_k25",
        "shadow_elo_k30",
        "shadow_elo_slope060",
        "shadow_elo_slope050",
    }
    assert forecast["elo"]["baseline"]["one_x_two"] != forecast["elo"]["experiments"]["shadow_elo_k30"]["one_x_two"]
    assert "late" not in first["admitted_snapshot_ids"]
    assert again["input_snapshot_hash"] == first["input_snapshot_hash"]
    assert again["prediction_frozen_at"] == first["prediction_frozen_at"]
    assert again["overwrite"] is False
    probs = deepcopy(forecast["poisson"]["one_x_two"])
    dc = deepcopy(forecast["dixon_coles"]["one_x_two"])
    elo = deepcopy(forecast["elo"]["baseline"]["one_x_two"])
    assert store.eligibility("target")["mode"] == "STRICT"
    original = store.archive_result(
        "target",
        dataset_kind=SYNTHETIC_ONLY,
        raw={"ft": [1, 0]},
        ft_home=1,
        ft_away=0,
        ht_home=None,
        ht_away=None,
        match_status="finished",
        completed_at=None,
        source_published_at=None,
        first_observed_at="2026-03-15T14:00:00+00:00",
    )
    revised = store.archive_result(
        "target",
        dataset_kind=SYNTHETIC_ONLY,
        raw={"ft": [2, 0]},
        ft_home=2,
        ft_away=0,
        ht_home=1,
        ht_away=0,
        match_status="finished",
        completed_at="2026-03-15T14:10:00+00:00",
        source_published_at="2026-03-15T14:12:00+00:00",
        first_observed_at="2026-03-15T14:11:00+00:00",
    )
    assert original["ht_home"] is None and original["completed_at"] is None
    assert [item["ft_home"] for item in store.results["target"]] == [1, 2]
    assert revised["version"] == 2
    kept = store.freezes["target"]["forecast"]
    assert kept["poisson"]["one_x_two"] == probs
    assert kept["dixon_coles"]["one_x_two"] == dc
    assert kept["elo"]["baseline"]["one_x_two"] == elo
    moved = store.review_kickoff(
        "target",
        scheduled_kickoff_at="2026-03-15T09:00:00+00:00",
        actual_kickoff_at="2026-03-15T09:30:00+00:00",
    )
    assert moved["freeze_valid"] is False
    assert moved["forecast"]["poisson"]["one_x_two"] == probs
    assert store.eligibility("target")["mode"] == "STRICT_INELIGIBLE"


def test_hash_mismatch_and_date_only_cannot_become_strict():
    store = ProvenanceStore()
    _approve(store)
    _history(store)
    store.freeze(_target(), prediction_frozen_at="2026-03-15T10:00:00+00:00", dataset_kind=SYNTHETIC_ONLY)
    store.snapshots[0].raw = b"tampered"
    failed = store.eligibility("target")
    assert failed["mode"] == "STRICT_INELIGIBLE"
    assert "SNAPSHOT_HASH_MISMATCH" in failed["reasons"]
    rows = [{"match_date": "2026-01-01", "ft_home": 1, "ft_away": 0}]
    assert classify_evidence(rows) == "DATE_ONLY_RESEARCH"
    labelled = store.eligibility("target", supplied_rows=rows)
    assert labelled["mode"] == "DATE_ONLY_RESEARCH"
    assert labelled["strict"] is False


def test_backup_round_trip_keeps_the_freeze(tmp_path):
    store = ProvenanceStore(tmp_path / "evidence.json")
    _approve(store)
    _history(store, 30)
    store.freeze(_target(), prediction_frozen_at="2026-03-15T10:00:00+00:00", dataset_kind=SYNTHETIC_ONLY)
    restored = ProvenanceStore(tmp_path / "evidence.json")
    assert restored.freezes["target"]["forecast"]["prediction_status"] == "SUCCESS"
    blob = store.export_bytes()
    other = ProvenanceStore()
    other.import_bytes(blob)
    assert other.freezes["target"]["input_snapshot_hash"] == store.freezes["target"]["input_snapshot_hash"]
