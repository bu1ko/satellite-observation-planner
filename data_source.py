"""Explicit downloads, validated catalogues, immutable timestamped snapshots."""

import hashlib
import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from models import SatelliteRecord, UTC, as_utc

ROOT = Path(__file__).resolve().parent
SNAPSHOTS = ROOT / "data"
EPHEMERIS = ROOT / "data" / "de421.bsp"
STATIONS_URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP=stations&FORMAT=json"
# Official Skyfield mirror of NASA/JPL DE421; NASA direct origin is recorded too.
EPHEMERIS_URL = "https://raw.githubusercontent.com/skyfielders/python-skyfield/master/ci/de421.bsp"


class DataSourceError(ValueError):
    """User-visible source, integrity, or catalogue validation error."""


@dataclass(frozen=True)
class CatalogSnapshot:
    records: tuple[SatelliteRecord, ...]
    metadata: dict
    path: Path

    @property
    def fetched_at(self) -> datetime:
        return as_utc(datetime.fromisoformat(self.metadata["fetched_at"]))


def parse_catalog(payload: bytes | str) -> tuple[SatelliteRecord, ...]:
    """Strict validation: reject malformed rows; latest epoch wins per ID.

    Same-ID, same-epoch conflicting raw fields reject the entire response,
    including conflicts among historical rows superseded by a later epoch.
    """
    try:
        rows = json.loads(payload)
    except (ValueError, UnicodeError) as exc:
        raise DataSourceError("轨道响应不是有效 JSON。") from exc
    if not isinstance(rows, list):
        raise DataSourceError("轨道响应必须是 JSON 列表。")
    latest, seen = {}, {}
    for index, row in enumerate(rows):
        try:
            record = SatelliteRecord(row)
        except ValueError as exc:
            raise DataSourceError(f"记录 {index + 1}: {exc}") from exc
        key = record.norad_id, record.epoch
        if key in seen and seen[key].omm != record.omm:
            raise DataSourceError(f"NORAD {record.norad_id} 同历元轨道冲突。")
        seen[key] = record
        if record.norad_id not in latest or record.epoch > latest[record.norad_id].epoch:
            latest[record.norad_id] = record
    return tuple(latest[key] for key in sorted(latest))


def read_snapshot(path: Path) -> CatalogSnapshot:
    path = Path(path)
    try:
        raw = path.read_bytes()
        metadata = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))
        if hashlib.sha256(raw).hexdigest() != metadata["sha256"]:
            raise DataSourceError("轨道快照哈希不匹配，请重新获取数据。")
        records = parse_catalog(raw)
        as_utc(datetime.fromisoformat(metadata["fetched_at"]))
        if metadata["record_count"] != len(records):
            raise DataSourceError("快照记录数与元数据不匹配。")
        if not isinstance(metadata["source_url"], str) or not metadata["source_url"].startswith("https://"):
            raise DataSourceError("快照缺少 HTTPS 来源 URL。")
        return CatalogSnapshot(records, metadata, path)
    except (OSError, KeyError, ValueError) as exc:
        raise DataSourceError(f"无法载入快照 {path.name}: {exc}") from exc


def list_snapshots(directory: Path = SNAPSHOTS) -> list[Path]:
    """Only snapshots with provenance; the old documentation sample stays separate."""
    return sorted((p for p in Path(directory).glob("stations_*.json")
                   if not p.name.endswith(".meta.json") and p.with_suffix(".meta.json").exists()), reverse=True)


def _download(url: str, timeout: int = 30) -> bytes:
    try:
        request = Request(url, headers={"User-Agent": "SI507-SatellitePlanner/1.0 (educational; cached requests)"})
        with urlopen(request, timeout=timeout) as response:
            return response.read()
    except (URLError, OSError, TimeoutError) as exc:
        raise DataSourceError(f"下载失败，请使用已有快照：{exc}") from exc


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(content)
    temporary.replace(path)


def fetch_stations(directory: Path = SNAPSHOTS, now: datetime | None = None) -> CatalogSnapshot:
    """Explicit request only. Reuse last good fetch for one hour; no retry loops."""
    now = as_utc(now or datetime.now(UTC))
    existing = list_snapshots(directory)
    if existing:
        try:
            previous = read_snapshot(existing[0])
        except DataSourceError:
            previous = None
        if previous and timedelta(0) <= now - previous.fetched_at < timedelta(hours=1):
            return previous
    raw = _download(STATIONS_URL)
    return save_snapshot(raw, STATIONS_URL, now, directory)


def save_snapshot(raw: bytes, source_url: str, fetched_at: datetime, directory: Path = SNAPSHOTS):
    """Archive an explicitly retrieved, unmodified response with its provenance."""
    now = as_utc(fetched_at)
    records = parse_catalog(raw)
    if not records:
        raise DataSourceError("CelesTrak 返回空目录；已有快照未被替换。")
    metadata = {
        "source_url": source_url, "fetched_at": now.isoformat(),
        "sha256": hashlib.sha256(raw).hexdigest(), "record_count": len(records),
        "raw_record_count": len(json.loads(raw)), "cleaning": "strict validation; latest epoch per NORAD ID; no skipped rows",
        "epoch_min": min(r.epoch for r in records).isoformat(),
        "epoch_max": max(r.epoch for r in records).isoformat(),
    }
    path = Path(directory) / f"stations_{now.strftime('%Y%m%dT%H%M%S%fZ')}.json"
    _atomic_write(path, raw)
    _atomic_write(path.with_suffix(".meta.json"), json.dumps(metadata, indent=2).encode())
    return read_snapshot(path)


@contextmanager
def open_ephemeris(path):
    from skyfield.api import load_file
    kernel = load_file(str(path))
    try:
        yield kernel
    finally:
        kernel.close()


def verify_ephemeris(path: Path = EPHEMERIS) -> dict:
    """Never download implicitly. Require a matching recorded content hash."""
    path = Path(path)
    try:
        metadata = json.loads(path.with_suffix(".meta.json").read_text())
        if hashlib.sha256(path.read_bytes()).hexdigest() != metadata["sha256"]:
            raise ValueError("星历哈希不匹配。")
        with open_ephemeris(path):
            pass
        return metadata
    except (OSError, ValueError, KeyError) as exc:
        raise DataSourceError("缺少有效星历，请显式下载 de421.bsp。") from exc


def fetch_ephemeris(path: Path = EPHEMERIS) -> Path:
    path = Path(path)
    if path.exists() and path.with_suffix(".meta.json").exists():
        try:
            verify_ephemeris(path)
            return path
        except DataSourceError:
            pass  # Explicit download can repair a corrupt local copy.
    raw = _download(EPHEMERIS_URL, timeout=120)
    if not raw.startswith(b"DAF/SPK"):
        raise DataSourceError("星历响应不是 SPK 文件。")
    _atomic_write(path, raw)
    metadata = {"source_url": EPHEMERIS_URL, "fetched_at": datetime.now(UTC).isoformat(),
                "sha256": hashlib.sha256(raw).hexdigest(), "size_bytes": len(raw)}
    _atomic_write(path.with_suffix(".meta.json"), json.dumps(metadata, indent=2).encode())
    verify_ephemeris(path)
    return path


def load_demo_catalog() -> list[dict]:
    """Read the official historical ISS example, only used by offline tests."""
    return json.loads((ROOT / "data" / "skyfield_iss_20240506.json").read_text(encoding="utf-8"))


def main():
    """Explicitly refresh real orbital data and verify/download the ephemeris."""
    snapshot = fetch_stations()
    print(f"Saved {len(snapshot.records)} satellites: {snapshot.path.name}")
    print(f"Source: {snapshot.metadata['source_url']}")
    print(f"Epochs: {snapshot.metadata['epoch_min']} .. {snapshot.metadata['epoch_max']}")
    print(f"Ephemeris: {fetch_ephemeris()}")


if __name__ == "__main__":
    main()
