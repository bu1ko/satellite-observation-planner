"""Physical filtering, UTC handling, real replay, and export consistency."""

import csv
import io
from datetime import datetime, timedelta

import numpy as np
import pytest

from scheduling import exhaustive_schedule
from models import Observer, ObservationInterval, ObservationSchedule
from data_source import open_ephemeris, EPHEMERIS
from export import CSV_FIELDS, direction, schedule_csv, schedule_rows
from prediction import create_plan
from prediction import event_windows, predict_observations, qualifying_runs, visibility_masks
from models import UTC, local_to_utc


def test_dst_and_cross_midnight():
    start = local_to_utc(datetime(2026, 12, 6, 23), "America/Detroit")
    end = local_to_utc(datetime(2026, 12, 7, 1), "America/Detroit")
    assert end - start == timedelta(hours=2)
    for wall_time in (datetime(2026, 3, 8, 2, 30), datetime(2026, 11, 1, 1, 30)):
        with pytest.raises(ValueError, match="夏令时"):
            local_to_utc(wall_time, "America/Detroit")


@pytest.mark.parametrize("start,end,weight", [(1, 1, 1), (2, 1, 1), (0, 1, -1), (0, 1, True)])
def test_invalid_intervals(interval, start, end, weight):
    with pytest.raises(ValueError):
        interval("invalid", start, end, weight)


def test_naive_times_and_overlapping_schedules_rejected(satellite, interval):
    with pytest.raises(ValueError, match="时区"):
        ObservationInterval("naive", satellite, datetime(2026, 1, 1), datetime(2026, 1, 2), 5)
    a, b = interval("a", 0, 3, 1), interval("b", 1, 4, 2)
    with pytest.raises(ValueError):
        ObservationSchedule((a, b), "dp")


def test_partial_passes_and_multiple_culminations():
    start = datetime(2026, 12, 6, tzinfo=UTC)
    end = start + timedelta(minutes=10)
    times = [start + timedelta(minutes=i) for i in (1, 2, 3, 5, 6, 7)]
    assert event_windows(start, end, True, times, [1, 1, 2, 0, 1, 1]) == [(start, times[2]), (times[3], end)]
    assert event_windows(start, end, True, [], []) == [(start, end)]
    assert event_windows(start, end, False, [], []) == []


def test_visibility_rules_cover_day_shadow_low_and_propagation():
    mask, reasons = visibility_masks([20, 30, 30, 19, 30], [-6, 0, -10, -10, -10],
                                     [True, True, False, True, True], [True, True, True, True, False], 20)
    assert list(mask) == [True, False, False, False, False]
    assert reasons == {"low_elevation": 1, "daylight": 1, "shadow": 1, "propagation_error": 1}
    assert list(qualifying_runs([True, True, False, True, False, True, True])) == [(0, 1), (3, 3), (5, 6)]


@pytest.fixture(scope="module")
def real_plan(replay):
    manifest, snapshot = replay
    return create_plan(snapshot.records, Observer(manifest["latitude"], manifest["longitude"]),
                       datetime.fromisoformat(manifest["start_utc"]), datetime.fromisoformat(manifest["end_utc"]),
                       {r.norad_id: 5 for r in snapshot.records})


def test_real_offline_replay_is_nonempty_optimal_and_deterministic(real_plan, replay):
    manifest, snapshot = replay
    report = real_plan.prediction
    assert report.intervals
    assert len(report.passes) > len(report.intervals)
    assert real_plan.dp.total_priority == exhaustive_schedule(report.intervals).total_priority
    assert all((i.end - i.start).total_seconds() >= 30 and i.max_elevation >= 20 for i in report.intervals)
    assert not report.satellite_issues
    again = predict_observations(snapshot.records, Observer(42.2808, -83.743),
                                 datetime.fromisoformat(manifest["start_utc"]), datetime.fromisoformat(manifest["end_utc"]), {})
    assert again.intervals == report.intervals


def test_real_intervals_satisfy_independent_skyfield_checks(real_plan):
    from skyfield.api import load
    ts = load.timescale(builtin=True)
    observer = Observer(42.2808, -83.743).as_skyfield()
    with open_ephemeris(EPHEMERIS) as eph:
        for interval in real_plan.prediction.intervals:
            times = ts.from_datetimes([interval.start, interval.peak_time, interval.end])
            satellite = interval.satellite.to_skyfield(ts)
            alt, az, _ = (satellite - observer).at(times).altaz()
            assert np.all(alt.degrees >= 20)
            assert np.all(satellite.at(times).is_sunlit(eph))
            sun_alt = (eph["earth"] + observer).at(times).observe(eph["sun"]).apparent().altaz()[0].degrees
            assert np.all(sun_alt <= -6)
            assert az.degrees[1] == pytest.approx(interval.peak_azimuth)


def test_visible_tracks_match_skyfield_at_every_sample(real_plan):
    from skyfield.api import load
    ts = load.timescale(builtin=True)
    observer = Observer(42.2808, -83.743).as_skyfield()
    for item in real_plan.prediction.intervals:
        samples = item.track
        assert (samples[0].time, samples[-1].time) == (item.start, item.end)
        assert all(0 < (b.time - a.time).total_seconds() <= 5 for a, b in zip(samples, samples[1:]))
        peak = max(samples, key=lambda s: s.elevation)
        assert (peak.time, peak.elevation) == (item.peak_time, item.max_elevation)
        times = ts.from_datetimes([s.time for s in samples])
        alt, az, distance = (item.satellite.to_skyfield(ts) - observer).at(times).altaz()
        np.testing.assert_allclose([s.elevation for s in samples], alt.degrees)
        np.testing.assert_allclose([s.azimuth for s in samples], az.degrees)
        np.testing.assert_allclose([s.distance_km for s in samples], distance.km)
        assert np.all(distance.km > 0)


def test_stale_window_short_window_and_no_pass(replay):
    manifest, snapshot = replay
    record = snapshot.records[0]
    start = record.epoch + timedelta(days=8)
    stale = predict_observations([record], Observer(42.2808, -83.743), start, start + timedelta(hours=1), {})
    assert not stale.intervals
    assert stale.diagnostics["stale_satellites"] == 1
    assert "7 天" in stale.satellite_issues[record.norad_id]
    start = record.epoch
    short = predict_observations([record], Observer(42.2808, -83.743), start, start + timedelta(seconds=10), {})
    assert not short.intervals
    no_pass = predict_observations([record], Observer(42.2808, -83.743), start, start + timedelta(hours=1), {}, 90)
    assert not no_pass.passes and not no_pass.intervals
    with pytest.raises(ValueError):
        predict_observations([record], Observer(0, 0), start, start, {})


def test_csv_matches_table_and_records_algorithm_and_provenance(real_plan, replay):
    _, snapshot = replay
    for schedule in (real_plan.dp, real_plan.greedy):
        rows = schedule_rows(schedule, "America/Detroit", snapshot.metadata)
        exported = list(csv.DictReader(io.StringIO(schedule_csv(schedule, "America/Detroit", snapshot.metadata).decode("utf-8-sig"))))
        assert len(exported) == schedule.observation_count
        assert exported == [{key: str(value) for key, value in row.items()} for row in rows]
        assert all(r["utc_offset_start"] == "-0500" and r["algorithm"] == schedule.algorithm for r in exported)
        assert all(r["snapshot_sha256"] == snapshot.metadata["sha256"] for r in exported)
    empty = schedule_csv(ObservationSchedule((), "dp"), "UTC").decode("utf-8-sig")
    assert next(csv.reader(io.StringIO(empty))) == CSV_FIELDS
    assert [direction(x) for x in (0, 90, 180, 270, 359)] == ["N", "E", "S", "W", "N"]


def test_too_short_qualified_pass_is_not_scheduled(real_plan):
    candidate = real_plan.prediction.intervals[0]
    report = predict_observations([candidate.satellite], Observer(42.2808, -83.743),
                                  candidate.start, candidate.start + timedelta(seconds=10), {})
    assert not report.intervals
    assert report.diagnostics["too_short_segments"] == 1


def test_propagation_failure_is_reported_without_scheduling(replay, monkeypatch):
    from models import SatelliteRecord
    class BrokenSatellite:
        def __sub__(self, other):
            return self
        def at(self, time):
            raise ValueError("SGP4 failure")
    monkeypatch.setattr(SatelliteRecord, "to_skyfield", lambda *args: BrokenSatellite())
    record = replay[1].records[0]
    report = predict_observations([record], Observer(0, 0), record.epoch, record.epoch + timedelta(hours=1), {})
    assert not report.intervals
    assert report.diagnostics["propagation_failures"] == 1
    assert "SGP4 failure" in report.satellite_issues[record.norad_id]
