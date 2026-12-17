import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.application import rc050_jleague_cards as jleague
from app.application import rc050_source_bridge as bridge
from app.application import rc050_source_evidence as evidence

APP = Path(__file__).resolve().parents[2]
CARD = jleague.CARD_BASE + "900000001"
WINDOWS_URL = "https://example.sporttery.cn/test"
AT = "2025-01-03T08:10:00+00:00"


def _card(*, ht=(1, 0), second=None, club="test-home", title="２０２５明治安田Ｊ１リーグ 第１節"):
    def period(label, score):
        if score is None:
            return ""
        h, a = score
        return f'<dd class="left-area">{h}</dd><dt class="png-bg">{label}</dt><dd class="right-area">{a}</dd>'
    h, a = ((0, 0) if second is None else tuple(x + y for x, y in zip(ht, second)))
    return f"""
    <h2 class="t-base">公式記録</h2><p class="t-txt">{title}</p>
    <div class="score-board-main"><table>
    <th id="team-name-l" class="team-name"><a href="http://www.jleague.jp/club/{club}/profile/">Home</a></th>
    <td class="score" rowspan="2">{h}</td>
    <td class="time">{period("前半", ht)}{period("後半", second)}</td>
    <td class="score" rowspan="2">{a}</td>
    <th id="team-name-r" class="team-name"><a href="http://www.jleague.jp/club/test-away/profile/">Away</a></th>
    </table></div>
    <thead><tr><th>日付</th><th>キックオフ時刻</th></tr></thead>
    <tbody><tr><td>2025/01/03</td><td>16:00</td></tr></tbody>
    """.encode()


def _windows(raw=b'{"synthetic_transport_test":true}'):
    return evidence.build(evidence.WINDOWS, "synthetic_windows_transport_test",
                          [(WINDOWS_URL, AT, evidence.SPORTTERY_METHOD, raw)], building_windows=True)


def test_official_candidates_are_not_authorization():
    registry = evidence.load_registry(APP / "configs/sources/v050-rc-sources.v1.json")
    assert len({(c["country"], c["league_id"]) for c in registry["candidates"]}) == 10
    assert all(c["status"] == "blocked" for c in registry["candidates"])
    assert registry["legacy"]["status"] == "legacy_unverified_provenance"
    assert registry["legacy"]["archived_rows"] == 2307
    assert registry["windows_local_channel"]["adapter"] == "windows_local_import_only"


def test_capture_retention_is_explicit_and_raw_is_immutable(tmp_path, monkeypatch):
    raw = _card(second=(1, 1))
    monkeypatch.setattr(jleague, "fetch_card", lambda _: (CARD, AT, raw))
    fingers = jleague.probe(["900000001"])
    assert not fingers["raw_retained"] and fingers["manifest"] is None
    assert fingers["observations"][0]["sha256"] == evidence.sha256(raw)
    assert fingers["observations"][0]["blocked_fields"] == ["completed_at_90", "version_first_seen_at"]
    with pytest.raises(ValueError, match="RETENTION_REQUIRES"):
        jleague.probe(["900000001"], inbox=tmp_path)
    assert not list(tmp_path.iterdir())
    output = jleague.probe(["900000001"], inbox=tmp_path, receipt_id="sample",
                           retention_reference="test-only-fixture")
    manifest = Path(output["manifest"])
    assert manifest == tmp_path / evidence.JLEAGUE / "sample/evidence/manifest.json"
    bundle = evidence.verify(manifest)
    (item,) = bundle.manifest["captures"]
    assert (manifest.parent / item["file"]).read_bytes() == raw
    assert item["source_url"] == CARD and item["collected_at"] == AT
    observed = jleague.inspect([manifest])[0]
    assert observed["blocked_fields"] == ["completed_at_90"]
    assert observed["observations"][0]["card"]["kickoff_at"] == "2025-01-03T07:00:00+00:00"
    assert observed["versions"]["ft_90"][0]["score"] == (2, 1)
    with pytest.raises(ValueError, match="RECEIPT_ALREADY_EXISTS"):
        evidence.publish(tmp_path, "sample", bundle)
    assert manifest.read_bytes() == bundle.manifest_raw


def test_score_version_episodes_and_exact_joint_observation(tmp_path):
    snapshots = [
        ("2025-01-03T07:50:00Z", _card()),
        ("2025-01-03T08:20:00Z", _card(second=(1, 0))),
        ("2025-01-03T08:30:00Z", _card(second=(1, 0)) + b"\n<!-- page chrome changed -->"),
        ("2025-01-03T08:40:00Z", _card(ht=(0, 0), second=(1, 0))),
        ("2025-01-03T08:50:00Z", _card(second=(1, 0))),
    ]
    manifests = []
    for i, (stamp, raw) in enumerate(snapshots):
        bundle = evidence.build(evidence.JLEAGUE, "synthetic test",
                                [(CARD, stamp, evidence.SYNTHETIC_METHOD, raw)], allow_synthetic=True)
        manifests.append(evidence.publish(tmp_path, f"capture-{i}", bundle))
    with pytest.raises(ValueError, match="CAPTURE_METHOD_INVALID"):
        jleague.inspect(manifests)
    (result,) = jleague.inspect(reversed(manifests), allow_synthetic=True)
    for score, first in (("ht", "07:50"), ("ft_90", "08:20"), ("joint", "08:20")):
        assert [x["first_seen_at"][11:16] for x in result["versions"][score]] == [first, "08:40", "08:50"]
    assert result["blocked_fields"] == ["completed_at_90"]
    assert result["status"] == "blocked"


def test_same_instant_different_bodies_fail_closed(tmp_path):
    manifests = [evidence.publish(tmp_path, f"receipt-{i}", evidence.build(evidence.JLEAGUE, "test",
                 [(CARD, AT, evidence.PUBLIC_METHOD, _card(ht=(i, 0), second=(1, 0)))])) for i in range(2)]
    with pytest.raises(ValueError, match="AMBIGUOUS_SAME_TIME_CARD_CAPTURES"):
        jleague.inspect(manifests)


def test_observed_half_time_correction_breaks_joint_continuity(tmp_path):
    bundle = evidence.build(evidence.JLEAGUE, "test",
        [(CARD, f"2025-01-03T08:{i}0:00Z", evidence.PUBLIC_METHOD, raw) for i, raw in enumerate(
            [_card(second=(1, 0)), _card(ht=(0, 0)), _card(second=(1, 0))])])
    manifest = evidence.publish(tmp_path, "three-versions", bundle)
    (result,) = jleague.inspect([manifest])
    assert len(result["versions"]["ft_90"]) == 1
    assert len(result["versions"]["joint"]) == 2


def test_no_proxy_completion_no_cup_ft_no_unknown_document():
    record = jleague.parse_card(_card(second=(3, 0), title="リーグカップ 延長戦"), CARD)
    assert record["ht"] == (1, 0) and record["ft_90"] is None and record["completed_at_90"] is None
    with pytest.raises(ValueError, match="JLEAGUE_OFFICIAL_CARD_MISSING"):
        jleague.parse_card(b"<h1>not a scorecard</h1>", CARD)


@pytest.mark.parametrize("bad", [
    "https://data.j-league.or.jp.evil.invalid/SFMS02/?match_card_id=900000001",
    "https://data.j-league.or.jp@evil.invalid/SFMS02/?match_card_id=900000001",
    "https://sporttery.cn/SFMS02/?match_card_id=900000001",
    "https://data.j-league.or.jp/SFMS02/?match_card_id=1&match_card_id=2",
    "https://data.j-league.or.jp:443/SFMS02/?match_card_id=1",
])
def test_only_exact_card_url_is_accepted(bad):
    with pytest.raises(ValueError):
        evidence.source_url(evidence.JLEAGUE, bad)


def test_no_redirect_or_arbitrary_request(monkeypatch):
    monkeypatch.setattr(jleague, "build_opener", lambda *_: pytest.fail("unexpected network"))
    with pytest.raises(ValueError, match="INVALID_MATCH_CARD_ID"):
        jleague.probe(["900000001", "https://sporttery.cn"])
    assert jleague._NoRedirect().redirect_request(None, None, None, None, None, "https://sporttery.cn") is None


def test_windows_sync_requires_out_of_band_digest_and_exact_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(jleague, "build_opener", lambda *_: pytest.fail("unexpected network"))
    packet = _windows()
    incoming = evidence.publish(tmp_path / "transport", "source", packet)
    inbox = tmp_path / "verified"
    with pytest.raises(ValueError, match="TRUSTED_WINDOWS_MANIFEST_SHA256_REQUIRED"):
        evidence.verify(incoming)
    with pytest.raises(ValueError, match="MANIFEST_SHA256_MISMATCH"):
        evidence.accept_windows(incoming, inbox, "unsafe", expected_manifest_sha256="0" * 64)
    copied = evidence.accept_windows(incoming, inbox, "receipt", expected_manifest_sha256=packet.manifest_sha256)
    assert incoming.read_bytes() == copied.read_bytes()
    assert evidence.verify(copied, expected_manifest_sha256=packet.manifest_sha256).blobs == packet.blobs
    with pytest.raises(ValueError, match="INVALID_RECEIPT_ID"):
        evidence.accept_windows(incoming, inbox, "../unsafe", expected_manifest_sha256=packet.manifest_sha256)
    (raw,) = (incoming.parent / "raw").iterdir()
    raw.write_bytes(b"X" * raw.stat().st_size)
    with pytest.raises(ValueError, match="RAW_SHA256_OR_SIZE_MISMATCH"):
        evidence.accept_windows(incoming, inbox, "retry", expected_manifest_sha256=packet.manifest_sha256)
    assert not (inbox / evidence.WINDOWS / "retry").exists()
    if os.name != "nt":
        with pytest.raises(ValueError, match="WINDOWS_LOCAL_ONLY"):
            evidence.pack_windows(tmp_path / "missing", inbox, "receipt", retention_reference="test")


def test_windows_raw_symlink_or_tampered_manifest_is_rejected(tmp_path):
    packet = _windows()
    incoming = evidence.publish(tmp_path, "source", packet)
    (raw,) = (incoming.parent / "raw").iterdir()
    outside = tmp_path / "outside"
    raw.rename(outside)
    try:
        raw.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(ValueError, match="EVIDENCE_FILE_UNAVAILABLE"):
        evidence.verify(incoming, expected_manifest_sha256=packet.manifest_sha256)
    incoming.write_bytes(incoming.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="MANIFEST_SHA256_MISMATCH"):
        evidence.verify(incoming, expected_manifest_sha256=packet.manifest_sha256)


def test_windows_pack_index_preserves_bytes_and_original_clock(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, "os", SimpleNamespace(name="nt"))
    raw = b'{"synthetic_transport_test":true}\r\n'
    (tmp_path / "source.raw").write_bytes(raw)
    index = tmp_path / "index.json"
    item = {"file": "source.raw", "source_url": WINDOWS_URL, "collected_at": AT}
    index.write_bytes(evidence.json_bytes([item]))
    manifest = evidence.pack_windows(index, tmp_path / "inbox", "packet", retention_reference="test-only")
    packet = evidence.verify(manifest, expected_manifest_sha256=evidence.sha256(manifest.read_bytes()))
    assert next(iter(packet.blobs.values())) == raw
    assert packet.manifest["captures"][0]["collected_at"] == AT
    index.write_bytes(evidence.json_bytes([{**item, "file": "../source.raw"}]))
    with pytest.raises(ValueError, match="WINDOWS_CAPTURE_INDEX_INVALID"):
        evidence.pack_windows(index, tmp_path / "inbox", "bad-packet", retention_reference="test-only")


@pytest.mark.parametrize(("field", "value"), [
    ("source_url", "https://sporttery.cn.invalid/test"),
    ("collected_at", "2025-01-03T16:10:00+08:00"),
    ("capture_method", "official_public_get"),
])
def test_windows_evidence_metadata_is_checked(tmp_path, field, value):
    packet = _windows()
    manifest = evidence.publish(tmp_path, "source", packet)
    import_data = json.loads(manifest.read_bytes())
    import_data["captures"][0][field] = value
    bad = evidence.json_bytes(import_data)
    manifest.write_bytes(bad)
    with pytest.raises(ValueError):
        evidence.verify(manifest, expected_manifest_sha256=evidence.sha256(bad))


def test_synthetic_smoke_and_link_tampering(tmp_path):
    manifest = bridge.smoke(tmp_path)
    with pytest.raises(ValueError, match="CAPTURE_METHOD_INVALID"):
        bridge.verify_linked(manifest)
    summary = bridge.verify_linked(manifest, allow_synthetic=True)
    assert summary["formal_authorization"] is False
    assert summary["normalized_rows"] == {"fixtures": 1, "history": 1, "results": 1}
    actuals = manifest.parent.parent / "results/manifest.json"
    doc = json.loads(actuals.read_bytes())
    doc["artifacts"][0]["collected_at"] = "2025-01-03T09:52:45+00:00"
    actuals.write_bytes(evidence.json_bytes(doc))
    with pytest.raises(ValueError, match="NORMALIZED_ARTIFACT_NOT_LINKED"):
        bridge.verify_linked(manifest, allow_synthetic=True)


def test_linked_result_rejects_rehashed_table_with_invalid_completion_order(tmp_path):
    manifest = bridge.smoke(tmp_path)
    actuals = manifest.parent.parent / "results"
    table_path, doc_path = actuals / "rows.csv", actuals / "manifest.json"
    table = table_path.read_bytes().replace(b"2025-01-03T09:52:00+00:00", b"2025-01-03T09:54:00+00:00")
    table_path.write_bytes(table)
    doc = json.loads(doc_path.read_bytes())
    doc["table"]["sha256"] = evidence.sha256(table)
    doc_path.write_bytes(evidence.json_bytes(doc))
    with pytest.raises(ValueError, match="NORMALIZED_BUNDLE_REJECTED"):
        bridge.verify_linked(manifest, allow_synthetic=True)
