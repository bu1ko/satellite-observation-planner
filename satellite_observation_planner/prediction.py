"""Reproducible Skyfield passes and explicitly sampled optical opportunities."""

import hashlib
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter

import numpy as np
from skyfield.api import load

from models import Observer, ObservationInterval, SatelliteRecord, ObservationSchedule, SkySample, finite, validate_window
from data_source import EPHEMERIS, open_ephemeris, verify_ephemeris
from scheduling import earliest_finish_schedule, weighted_interval_schedule


@dataclass(frozen=True)
class PassPrediction:
    """One geometric pass, clipped to the requested window; peak is sampled."""

    satellite: SatelliteRecord
    start: datetime
    end: datetime
    peak_time: datetime
    max_elevation: float
    start_azimuth: float
    peak_azimuth: float
    end_azimuth: float
    accepted_intervals: int
    rejected_samples: dict


@dataclass(frozen=True)
class PredictionReport:
    intervals: tuple[ObservationInterval, ...]
    passes: tuple[PassPrediction, ...]
    diagnostics: dict
    satellite_issues: dict[int, str]
    elapsed_seconds: float


def event_windows(start, end, initially_above, event_times, event_codes):
    """Pair rise/set events without assuming triplets or one culmination per pass."""
    active = start if initially_above else None
    windows = []
    for instant, code in zip(event_times, event_codes):
        if code == 0 and active is None:
            active = max(start, instant)
        elif code == 2 and active is not None:
            if active < min(end, instant):
                windows.append((active, min(end, instant)))
            active = None
    if active is not None and active < end:
        windows.append((active, end))
    return windows


def qualifying_runs(mask):
    """Inclusive first/last indices of contiguous True samples."""
    first = None
    for index, qualified in enumerate(mask):
        if qualified and first is None:
            first = index
        if first is not None and (not qualified or index == len(mask) - 1):
            last = index if qualified else index - 1
            yield first, last
            first = None


def visibility_masks(altitudes, sun_altitudes, sunlit, valid, minimum_elevation):
    """Reasons are independent counts, so one sample may have several reasons."""
    reasons = {
        "low_elevation": np.asarray(altitudes) < minimum_elevation,
        "daylight": np.asarray(sun_altitudes) > -6.0,
        "shadow": ~np.asarray(sunlit, dtype=bool),
        "propagation_error": ~np.asarray(valid, dtype=bool),
    }
    qualified = ~np.logical_or.reduce(list(reasons.values()))
    return qualified, {key: int(np.count_nonzero(mask)) for key, mask in reasons.items()}


def _sample_times(start, end, step=5):
    seconds = (end - start).total_seconds()
    offsets = np.arange(0.0, seconds, step).tolist()
    offsets.append(seconds)
    return [start + timedelta(seconds=float(offset)) for offset in offsets]


def predict_observations(
    records: list[SatelliteRecord] | tuple[SatelliteRecord, ...],
    observer: Observer, start: datetime, end: datetime,
    priorities: dict[int, int], minimum_elevation: float = 20,
    ephemeris_path: Path = EPHEMERIS,
) -> PredictionReport:
    """No downloads. 5s samples, minimum 30s intervals, +/-7d epoch policy.

    All window endpoints must be within seven days of each selected record's
    epoch. Stale/failed satellites are explicitly reported and never scheduled.
    This is a sampled geometric estimate, not a naked-eye visibility guarantee.
    """
    started = perf_counter()
    start, end = validate_window(start, end)
    if end - start > timedelta(days=7):
        raise ValueError("观测窗口不能超过 7 天。")
    minimum_elevation = finite(minimum_elevation, "minimum_elevation")
    if not 0 <= minimum_elevation <= 90:
        raise ValueError("最低仰角必须在 0–90°。")
    records = tuple(records)
    if len({r.norad_id for r in records}) != len(records):
        raise ValueError("Duplicate satellite IDs.")
    for record in records:
        weight = priorities.get(record.norad_id, 5)
        if type(weight) is not int or not 1 <= weight <= 10:
            raise ValueError("每颗卫星的优先级必须为 1–10 的整数。")
    if not records:
        return PredictionReport((), (), {"geometric_passes": 0, "accepted_intervals": 0}, {}, perf_counter() - started)
    verify_ephemeris(ephemeris_path)
    ts = load.timescale(builtin=True)
    topos = observer.as_skyfield()
    intervals, passes, issues = [], [], {}
    counters = Counter()
    with open_ephemeris(ephemeris_path) as eph:
        earth, sun = eph["earth"], eph["sun"]
        for record in records:
            if max(abs(start - record.epoch), abs(end - record.epoch)) > timedelta(days=7):
                issues[record.norad_id] = "轨道历元与窗口相距超过 7 天；请更新数据或选择匹配的历史日期。"
                counters["stale_satellites"] += 1
                continue
            satellite = record.to_skyfield(ts)
            difference = satellite - topos
            try:
                t0, t1 = ts.from_datetime(start), ts.from_datetime(end)
                initial_alt = difference.at(t0).altaz()[0].degrees
                event_times, codes = satellite.find_events(topos, t0, t1, altitude_degrees=minimum_elevation)
                windows = event_windows(start, end, initial_alt >= minimum_elevation,
                                        event_times.utc_datetime(), codes)
                if not windows:
                    counters["no_pass_satellites"] += 1
                    initial_position = satellite.at(t0)
                    if initial_position.message or not np.all(np.isfinite(initial_position.xyz.km)):
                        issues[record.norad_id] = f"轨道传播失败：{initial_position.message or 'nonfinite position'}"
                        counters["propagation_failures"] += 1
                    else:
                        issues[record.norad_id] = "窗口内没有达到最低仰角的过境。"
                for rise, setting in windows:
                    datetimes = _sample_times(rise, setting)
                    times = ts.from_datetimes(datetimes)
                    satellite_position = satellite.at(times)
                    altitude, azimuth, distance = difference.at(times).altaz()
                    altitudes, azimuths = altitude.degrees, azimuth.degrees
                    sun_altitudes = (earth + topos).at(times).observe(sun).apparent().altaz()[0].degrees
                    sunlit = satellite_position.is_sunlit(eph)
                    messages = satellite_position.message
                    message_valid = np.ones(len(datetimes), dtype=bool) if messages is None else np.array([m is None for m in messages])
                    valid = (message_valid & np.all(np.isfinite(satellite_position.xyz.km), axis=0)
                             & np.isfinite(altitudes) & np.isfinite(azimuths) & np.isfinite(sun_altitudes)
                             & np.isfinite(distance.km) & (distance.km > 0))
                    qualified, rejected = visibility_masks(altitudes, sun_altitudes, sunlit, valid, minimum_elevation)
                    counters.update(rejected)
                    accepted = 0
                    for first, last in qualifying_runs(qualified):
                        interval_start, interval_end = datetimes[first], datetimes[last]
                        if (interval_end - interval_start).total_seconds() < 30:
                            counters["too_short_segments"] += 1
                            continue
                        peak = first + int(np.argmax(altitudes[first:last + 1]))
                        identifier = hashlib.sha256(
                            f"{record.norad_id}:{interval_start.isoformat()}:{interval_end.isoformat()}".encode()
                        ).hexdigest()[:24]
                        track = tuple(SkySample(datetimes[i], float(azimuths[i]), float(altitudes[i]),
                                                float(distance.km[i])) for i in range(first, last + 1))
                        intervals.append(ObservationInterval(
                            identifier, record, interval_start, interval_end, priorities.get(record.norad_id, 5),
                            float(altitudes[peak]), float(azimuths[first]), float(azimuths[peak]),
                            float(azimuths[last]), datetimes[peak], track=track,
                        ))
                        accepted += 1
                    if np.any(valid):
                        peak = int(np.argmax(np.where(valid, altitudes, -np.inf)))
                        passes.append(PassPrediction(
                            record, rise, setting, datetimes[peak], float(altitudes[peak]),
                            float(azimuths[0]), float(azimuths[peak]), float(azimuths[-1]), accepted, rejected,
                        ))
                    else:
                        counters["propagation_failures"] += 1
                        issues[record.norad_id] = "过境内全部采样点传播失败。"
            except (ValueError, ArithmeticError) as exc:
                counters["propagation_failures"] += 1
                issues[record.norad_id] = f"轨道或星历计算失败：{exc}"
    intervals.sort(key=lambda i: (i.start, i.end, i.interval_id))
    passes.sort(key=lambda p: (p.start, p.satellite.norad_id))
    counters["geometric_passes"] = len(passes)
    counters["accepted_intervals"] = len(intervals)
    return PredictionReport(tuple(intervals), tuple(passes), dict(counters), issues, perf_counter() - started)


@dataclass(frozen=True)
class PlanningResult:
    """A prediction report and two schedules scored on identical candidates."""

    prediction: PredictionReport
    dp: ObservationSchedule
    greedy: ObservationSchedule
    dp_seconds: float
    greedy_seconds: float


def create_plan(records, observer, start, end, priorities, minimum_elevation=20, **kwargs):
    """Predict candidates once, then measure each scheduler independently."""
    prediction = predict_observations(records, observer, start, end, priorities, minimum_elevation, **kwargs)
    started = perf_counter()
    dp = weighted_interval_schedule(prediction.intervals)
    dp_seconds = perf_counter() - started
    started = perf_counter()
    greedy = earliest_finish_schedule(prediction.intervals)
    greedy_seconds = perf_counter() - started
    return PlanningResult(prediction, dp, greedy, dp_seconds, greedy_seconds)


def replay_plan():
    """Reproduce the pinned real snapshot and dates without network access."""
    import json
    from data_source import ROOT, read_snapshot

    manifest = json.loads((ROOT / "data" / "demo.json").read_text())
    snapshot = read_snapshot(ROOT / manifest["snapshot"])
    observer = Observer(manifest["latitude"], manifest["longitude"], manifest["elevation_m"], manifest["timezone"])
    result = create_plan(snapshot.records, observer, datetime.fromisoformat(manifest["start_utc"]),
                         datetime.fromisoformat(manifest["end_utc"]),
                         {r.norad_id: manifest["default_priority"] for r in snapshot.records},
                         manifest["minimum_elevation"])
    return manifest, snapshot, result


def main():
    """Run a fixed offline replay and export both schedules."""
    import argparse
    from data_source import ROOT
    from export import schedule_csv

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "exports")
    args = parser.parse_args()
    manifest, snapshot, result = replay_plan()
    args.output.mkdir(parents=True, exist_ok=True)
    print(f"Snapshot: {snapshot.path.name} ({len(snapshot.records)} records)")
    print(f"Passes: {len(result.prediction.passes)}, candidates: {len(result.prediction.intervals)}")
    for schedule, seconds in [(result.dp, result.dp_seconds), (result.greedy, result.greedy_seconds)]:
        path = args.output / f"observations_{schedule.algorithm}.csv"
        path.write_bytes(schedule_csv(schedule, manifest["timezone"], snapshot.metadata))
        print(f"{schedule.algorithm}: score={schedule.total_priority}, count={schedule.observation_count}, scheduling_ms={seconds * 1000:.4f}; {path}")
    print(f"Prediction seconds: {result.prediction.elapsed_seconds:.4f}")


if __name__ == "__main__":
    main()
