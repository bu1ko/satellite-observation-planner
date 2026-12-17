"""Source errors must not destroy a previously usable offline snapshot."""

import json
from datetime import datetime, timedelta
from urllib.error import URLError

import pytest

from models import SatelliteRecord
import data_source as source
from models import UTC


def test_newest_epoch_wins_independent_of_order(omm):
    newer = {**omm, "EPOCH": "2024-05-07T00:00:00", "MEAN_ANOMALY": 20}
    for rows in ([omm, newer], [newer, omm]):
        records = source.parse_catalog(json.dumps(rows))
        assert len(records) == 1
        assert records[0].omm == newer


def test_equal_epoch_conflict_rejected_even_if_superseded(omm):
    conflict = {**omm, "MEAN_ANOMALY": 10}
    newer = {**omm, "EPOCH": "2024-05-07T00:00:00"}
    with pytest.raises(source.DataSourceError, match="冲突"):
        source.parse_catalog(json.dumps([omm, newer, conflict]))


@pytest.mark.parametrize("payload", ['{"error":"rate limited"}', '<html>error</html>', '[null]'])
def test_bad_responses_rejected(payload):
    with pytest.raises(source.DataSourceError):
        source.parse_catalog(payload)


def test_empty_response_and_missing_field(omm):
    assert source.parse_catalog("[]") == ()
    del omm["BSTAR"]
    with pytest.raises(source.DataSourceError, match="BSTAR"):
        source.parse_catalog(json.dumps([omm]))


@pytest.mark.parametrize("key,value", [("NORAD_CAT_ID", True), ("NORAD_CAT_ID", 1000000000),
                                      ("MEAN_MOTION", 0), ("ECCENTRICITY", 1),
                                      ("INCLINATION", 181), ("BSTAR", float("nan")),
                                      ("TIME_SYSTEM", "TAI"), ("EPOCH", "bad")])
def test_invalid_omm_values(omm, key, value):
    with pytest.raises(ValueError):
        SatelliteRecord({**omm, key: value})


def test_large_ids_missing_name_and_defensive_copy(omm):
    for identifier in (100001, 999999999):
        record = SatelliteRecord({**omm, "NORAD_CAT_ID": identifier, "OBJECT_NAME": ""})
        assert record.norad_id == identifier
        assert record.name == f"NORAD {identifier}"
        copy = record.omm
        copy["NORAD_CAT_ID"] = 1
        assert record.omm["NORAD_CAT_ID"] == identifier
        engine = record.to_skyfield()
        assert engine.target == -100000 - identifier
        reference = SatelliteRecord(omm).to_skyfield()
        assert engine.at(engine.epoch).xyz.km == pytest.approx(reference.at(reference.epoch).xyz.km)


def test_snapshot_roundtrip_hash_and_download_failure(omm, tmp_path, monkeypatch):
    old = datetime(2026, 12, 6, tzinfo=UTC)
    raw = json.dumps([omm]).encode()
    saved = source.save_snapshot(raw, source.STATIONS_URL, old, tmp_path)
    assert source.read_snapshot(saved.path).records[0].omm == omm
    assert saved.path.read_bytes() == raw
    def fail(*args, **kwargs):
        raise source.DataSourceError("offline")
    monkeypatch.setattr(source, "_download", fail)
    # Hourly refresh guard succeeds without any network call.
    assert source.fetch_stations(tmp_path, old + timedelta(minutes=20)).path == saved.path
    with pytest.raises(source.DataSourceError, match="offline"):
        source.fetch_stations(tmp_path, old + timedelta(hours=2))
    assert source.read_snapshot(saved.path).records[0].omm == omm
    saved.path.write_bytes(raw + b" ")
    with pytest.raises(source.DataSourceError, match="哈希"):
        source.read_snapshot(saved.path)


def test_empty_download_does_not_create_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(source, "_download", lambda *args, **kwargs: b"[]")
    with pytest.raises(source.DataSourceError, match="空目录"):
        source.fetch_stations(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_timeout_becomes_actionable_error(monkeypatch):
    def fail(*args, **kwargs):
        raise URLError("timed out")
    monkeypatch.setattr(source, "urlopen", fail)
    with pytest.raises(source.DataSourceError, match="已有快照"):
        source._download(source.STATIONS_URL)


def test_explicit_download_is_archived_with_real_bytes(omm, tmp_path, monkeypatch):
    raw = json.dumps([omm, omm]).encode()
    monkeypatch.setattr(source, "_download", lambda url: raw)
    snapshot = source.fetch_stations(tmp_path)
    assert snapshot.path.read_bytes() == raw
    assert snapshot.metadata["raw_record_count"] == 2
    assert snapshot.metadata["record_count"] == 1
    assert snapshot.metadata["source_url"] == source.STATIONS_URL


def test_csv_roundtrip_and_bad_rows(tmp_path):
    raw = (source.SNAPSHOTS / "visual_20261214T183853000000Z.csv").read_bytes()
    header, line, *_ = raw.splitlines()
    payload = b"\xef\xbb\xbf" + header + b"\r\n" + line + b"\r\n" + line
    snap = source.save_snapshot(payload, source.GROUP_URLS["visual"], datetime.now(UTC),
                                tmp_path, group="visual")
    assert snap.path.suffix == ".csv" and snap.path.read_bytes() == payload
    assert snap.metadata["raw_record_count"] == 2 and len(snap.records) == 1
    assert source.list_snapshots(tmp_path, "visual") == [snap.path]
    assert not source.list_snapshots(tmp_path, "stations")
    for bad in (header + b"\n" + line + b",extra", header + b"\n" + b"short",
                header + b",EPOCH\n" + line, header + b'\n"bad'):
        with pytest.raises(source.DataSourceError):
            source.parse_catalog(bad)


def test_group_cache_independent_and_expires_after_two_hours(tmp_path, monkeypatch):
    calls = []
    def download(url):
        calls.append(url)
        group = next(g for g, u in source.GROUP_URLS.items() if u == url)
        return next(source.SNAPSHOTS.glob(f"{group}_*.csv")).read_bytes()
    monkeypatch.setattr(source, "_download", download)
    now = datetime(2026, 12, 14, tzinfo=UTC)
    first = source.fetch_group("stations", tmp_path, now)
    other = source.fetch_group("science", tmp_path, now)
    assert other.path != first.path
    assert source.fetch_stations(tmp_path, now + timedelta(minutes=119)).path == first.path
    assert source.fetch_stations(tmp_path, now + timedelta(hours=2)).path != first.path
    with pytest.raises(source.DataSourceError):
        source.fetch_group("unknown", tmp_path, now)
    assert calls == [source.GROUP_URLS[g] for g in ("stations", "science", "stations")]


def test_combined_catalog_latest_provenance_and_conflict(tmp_path, omm):
    now = datetime(2026, 12, 14, tzinfo=UTC)
    def make(group, row):
        return source.save_snapshot(json.dumps([row]).encode(), source.GROUP_URLS[group],
                                    now, tmp_path, group=group)
    older = make("stations", omm)
    newer = make("visual", {**omm, "EPOCH": "2024-05-08T00:00:00"})
    for snapshots in ({"stations": older, "visual": newer}, {"visual": newer, "stations": older}):
        combined = source.merge_catalogs(snapshots)
        assert combined.records == newer.records
        assert set(combined.groups[25544]) == {"visual", "stations"}
        assert combined.sources[25544] == newer.metadata
    conflict = make("science", {**omm, "MEAN_ANOMALY": 10})
    with pytest.raises(source.DataSourceError, match="冲突"):
        source.merge_catalogs({"stations": older, "science": conflict, "visual": newer})
