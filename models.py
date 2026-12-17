"""Domain objects independent of the Streamlit interface."""

import json
from dataclasses import InitVar, dataclass, field
from datetime import datetime, timezone
from math import isfinite
from typing import Mapping
from zoneinfo import ZoneInfo

from skyfield.api import EarthSatellite, load, wgs84
from skyfield.toposlib import GeographicPosition

UTC = timezone.utc


def as_utc(value: datetime) -> datetime:
    """Reject naive datetimes; return an aware UTC instant."""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("时间必须包含时区。")
    return value.astimezone(UTC)


def local_to_utc(value: datetime, timezone_name: str) -> datetime:
    """Reject nonexistent and ambiguous wall times instead of silently guessing DST."""
    if value.tzinfo is not None:
        raise ValueError("本地输入应为无时区的日期时间。")
    zone = ZoneInfo(timezone_name)
    candidates = set()
    for fold in (0, 1):
        candidate = value.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if candidate.astimezone(zone).replace(tzinfo=None) == value:
            candidates.add(candidate)
    if len(candidates) != 1:
        raise ValueError("该本地时间不存在或有夏令时歧义，请换一个时间或使用 UTC。")
    return candidates.pop()


def validate_window(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    start, end = as_utc(start), as_utc(end)
    if start >= end:
        raise ValueError("结束时间必须晚于开始时间。")
    return start, end


def finite(value, label: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be numeric, not boolean.")
    try:
        result = float(value)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{label} must be numeric.") from exc
    if not isfinite(result):
        raise ValueError(f"{label} must be finite.")
    return result


def _build_satellite(fields, epoch, identifier, name, timescale):
    # sgp4 2.27 limits its *label* to Alpha-5 (339999); that number is
    # not an orbital parameter. Keep the full catalogue ID in our record
    # and Skyfield target; use label 0 only inside that legacy backend.
    normalized = {**fields, "OBJECT_NAME": name, "OBJECT_ID": fields.get("OBJECT_ID") or "",
                  "EPOCH": epoch.replace(tzinfo=None).isoformat(timespec="microseconds"),
                  "NORAD_CAT_ID": identifier if identifier <= 339999 else 0}
    satellite = EarthSatellite.from_omm(timescale, normalized)
    satellite.target = -100000 - identifier
    return satellite


@dataclass(frozen=True)
class Observer:
    """A WGS84 observing location and display timezone.

    Invariants: latitude is in [-90, 90], longitude in [-180, 180],
    coordinates and ellipsoid height are finite, and timezone is an IANA name.
    Elevation is in meters above the WGS84 ellipsoid, not terrain clearance.
    """

    latitude: float
    longitude: float
    elevation_m: float = 0.0
    timezone: str = "America/Detroit"

    def __post_init__(self) -> None:
        for name in ("latitude", "longitude", "elevation_m"):
            object.__setattr__(self, name, finite(getattr(self, name), name))
        if not isfinite(self.latitude) or not -90 <= self.latitude <= 90:
            raise ValueError("Latitude must be finite and between -90 and 90 degrees.")
        if not isfinite(self.longitude) or not -180 <= self.longitude <= 180:
            raise ValueError("Longitude must be finite and between -180 and 180 degrees.")
        if not isfinite(self.elevation_m):
            raise ValueError("Elevation must be finite.")
        ZoneInfo(self.timezone)

    def as_skyfield(self) -> GeographicPosition:
        """Return this observer in Skyfield's WGS84 coordinate system."""
        return wgs84.latlon(self.latitude, self.longitude, elevation_m=self.elevation_m)


@dataclass(frozen=True)
class SatelliteRecord:
    """Validated CelesTrak GP OMM. Identity is a 1–9 digit NORAD ID.

    Epoch is UTC. Orbital values are finite with physical ranges checked.
    The raw JSON is stored immutably; ``omm`` returns a defensive copy.
    Only CelesTrak's omitted EARTH/TEME/UTC/SGP4 constants are assumed.
    """

    elements: InitVar[Mapping]
    norad_id: int = field(init=False)
    name: str = field(init=False)
    epoch: datetime = field(init=False)
    inclination: float = field(init=False)
    _omm_json: str = field(init=False, repr=False)

    def __post_init__(self, elements: Mapping) -> None:
        if not isinstance(elements, Mapping):
            raise ValueError("OMM record must be an object.")
        fields = dict(elements)
        try:
            raw_id = fields["NORAD_CAT_ID"]
            identifier = int(raw_id)
            if isinstance(raw_id, bool) or str(identifier) != str(raw_id).strip() or not 1 <= identifier <= 999999999:
                raise ValueError("NORAD_CAT_ID must be a positive 1–9 digit integer.")
            epoch = datetime.fromisoformat(str(fields["EPOCH"]).replace("Z", "+00:00"))
            epoch = as_utc(epoch.replace(tzinfo=UTC) if epoch.tzinfo is None else epoch)
            ranges = {
                "MEAN_MOTION": (0, float("inf")), "ECCENTRICITY": (0, 1),
                "INCLINATION": (0, 180), "RA_OF_ASC_NODE": (0, 360),
                "ARG_OF_PERICENTER": (0, 360), "MEAN_ANOMALY": (0, 360),
            }
            for key, (lower, upper) in ranges.items():
                number = finite(fields[key], key)
                if number < lower or number > upper or (key == "MEAN_MOTION" and number == 0) or (key == "ECCENTRICITY" and number == 1):
                    raise ValueError(f"{key} is outside its valid range.")
            for key in ("BSTAR", "MEAN_MOTION_DOT", "MEAN_MOTION_DDOT"):
                finite(fields[key], key)
            for key in ("EPHEMERIS_TYPE", "ELEMENT_SET_NO", "REV_AT_EPOCH"):
                value = finite(fields[key], key)
                if value != int(value) or value < 0:
                    raise ValueError(f"{key} must be a nonnegative integer.")
            if not isinstance(fields["CLASSIFICATION_TYPE"], str) or len(fields["CLASSIFICATION_TYPE"]) != 1:
                raise ValueError("Invalid classification type.")
            for key, expected in {"CENTER_NAME": "EARTH", "REF_FRAME": "TEME", "TIME_SYSTEM": "UTC", "MEAN_ELEMENT_THEORY": "SGP4"}.items():
                if key in fields and fields[key] != expected:
                    raise ValueError(f"Unsupported {key}.")
            name = str(fields.get("OBJECT_NAME") or "").strip() or f"NORAD {identifier}"
            # Check that the installed SGP4 parser also accepts the complete record.
            _build_satellite(fields, epoch, identifier, name, load.timescale(builtin=True))
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Invalid OMM record: {exc}") from exc
        object.__setattr__(self, "norad_id", identifier)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "epoch", epoch)
        object.__setattr__(self, "inclination", float(fields["INCLINATION"]))
        object.__setattr__(self, "_omm_json", json.dumps(fields, sort_keys=True, allow_nan=False))

    @property
    def omm(self) -> dict:
        return json.loads(self._omm_json)

    def to_skyfield(self, timescale=None) -> EarthSatellite:
        return _build_satellite(self.omm, self.epoch, self.norad_id, self.name,
                                timescale or load.timescale(builtin=True))


@dataclass(frozen=True, slots=True)
class SkySample:
    """Topocentric line of sight at one UTC sample (degrees and slant range)."""

    time: datetime
    azimuth: float
    elevation: float
    distance_km: float


@dataclass(frozen=True)
class ObservationInterval:
    """A fixed positive [start, end) interval with nonnegative integer priority.

    Directions are degrees clockwise from north. Peak is a sampled maximum,
    inside the interval; scheduling never truncates or moves these endpoints.
    """

    interval_id: str
    satellite: SatelliteRecord
    start: datetime
    end: datetime
    priority: int
    max_elevation: float = 0.0
    start_azimuth: float = 0.0
    peak_azimuth: float = 0.0
    end_azimuth: float = 0.0
    peak_time: datetime | None = None
    track: tuple[SkySample, ...] = field(default=(), repr=False)

    def __post_init__(self) -> None:
        start, end = validate_window(self.start, self.end)
        if not isinstance(self.interval_id, str) or not self.interval_id.strip():
            raise ValueError("Interval ID is required.")
        if not isinstance(self.satellite, SatelliteRecord):
            raise ValueError("SatelliteRecord is required.")
        if type(self.priority) is not int or self.priority < 0:
            raise ValueError("Priority must be a nonnegative integer.")
        for key in ("max_elevation", "start_azimuth", "peak_azimuth", "end_azimuth"):
            number = finite(getattr(self, key), key)
            upper = 90 if key == "max_elevation" else 360
            if not 0 <= number <= upper:
                raise ValueError(f"Invalid {key}.")
            object.__setattr__(self, key, number)
        peak = as_utc(self.peak_time) if self.peak_time is not None else start + (end - start) / 2
        if not start <= peak <= end:
            raise ValueError("Peak must lie inside the interval.")
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)
        object.__setattr__(self, "peak_time", peak)


@dataclass(frozen=True)
class ObservationSchedule:
    """Chronological, unique, non-overlapping intervals for one algorithm."""

    intervals: tuple[ObservationInterval, ...]
    algorithm: str

    def __post_init__(self) -> None:
        intervals = tuple(self.intervals)
        if not self.algorithm:
            raise ValueError("Algorithm name is required.")
        if len({i.interval_id for i in intervals}) != len(intervals):
            raise ValueError("Duplicate interval IDs.")
        if any(a.end > b.start for a, b in zip(intervals, intervals[1:])):
            raise ValueError("Schedule must be chronological and non-overlapping.")
        object.__setattr__(self, "intervals", intervals)

    @property
    def total_priority(self) -> int:
        return sum(i.priority for i in self.intervals)

    @property
    def observation_count(self) -> int:
        return len(self.intervals)
