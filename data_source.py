"""Explicit downloads, validated catalogues, immutable timestamped snapshots."""

import csv
import gzip
import hashlib
import io
import json
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from models import SatelliteRecord, UTC, as_utc

ROOT = Path(__file__).resolve().parent
SNAPSHOTS = ROOT / "data"
EPHEMERIS = ROOT / "data" / "de421.bsp"
GROUPS = {"stations": "空间站", "visual": "明亮目标", "weather": "气象卫星", "science": "科学卫星"}
DEFAULT_GROUPS = ("stations", "visual")
GROUP_URLS = {group: f"https://celestrak.org/NORAD/elements/gp.php?GROUP={group}&FORMAT=csv"
              for group in GROUPS}
STATIONS_URL = GROUP_URLS["stations"]
CACHE_TTL = timedelta(hours=2)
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


def _rows(payload: bytes | str) -> list:
    """Accept both archived JSON and current CSV, without changing the raw snapshot."""
    try:
        text = payload.decode("utf-8-sig") if isinstance(payload, bytes) else payload
        if text.lstrip().startswith(("[", "{")):
            rows = json.loads(text)
            if not isinstance(rows, list):
                raise DataSourceError("轨道 JSON 必须是列表。")
            return rows
        reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
        header = reader.fieldnames or []
        if not {"NORAD_CAT_ID", "EPOCH"}.issubset(header) or len(set(header)) != len(header):
            raise DataSourceError("无效的轨道 CSV 表头。")
        rows = []
        for row in reader:
            if None in row or None in row.values():
                raise DataSourceError(f"CSV 第 {reader.line_num} 行列数不匹配。")
            rows.append(row)
        return rows
    except (json.JSONDecodeError, UnicodeError, csv.Error) as exc:
        raise DataSourceError("无法解析轨道数据。") from exc


def _validated_records(rows):
    for index, row in enumerate(rows, 1):
        try:
            yield SatelliteRecord(row)
        except ValueError as exc:
            raise DataSourceError(f"记录 {index}: {exc}") from exc


def _latest(records):
    """Strict validation: reject malformed rows; latest epoch wins per ID.

    Same-ID, same-epoch conflicting raw fields reject the entire response,
    including conflicts among historical rows superseded by a later epoch.
    """
    latest, seen = {}, {}
    for record in records:
        key = record.norad_id, record.epoch
        if key in seen and seen[key].omm != record.omm:
            raise DataSourceError(f"NORAD {record.norad_id} 同历元轨道冲突。")
        seen[key] = record
        if record.norad_id not in latest or record.epoch > latest[record.norad_id].epoch:
            latest[record.norad_id] = record
    return tuple(latest[key] for key in sorted(latest))


def parse_catalog(payload: bytes | str) -> tuple[SatelliteRecord, ...]:
    return _latest(_validated_records(_rows(payload)))


@dataclass(frozen=True)
class Catalog:
    records: tuple[SatelliteRecord, ...]
    groups: dict[int, list[str]]
    sources: dict[int, dict]


def merge_catalogs(snapshots: dict[str, CatalogSnapshot]) -> Catalog:
    """Pick each orbit once, preserve all memberships and the winning source."""
    groups, sources = {}, {}
    for group, snapshot in snapshots.items():
        if group not in GROUPS or snapshot.metadata.get("group", "stations") != group:
            raise DataSourceError(f"快照分类与所选目录不符：{group}")
        for record in snapshot.records:
            groups.setdefault(record.norad_id, []).append(group)
            sources.setdefault((record.norad_id, record.epoch), snapshot.metadata)
    records = _latest(r for snapshot in snapshots.values() for r in snapshot.records)
    return Catalog(records, groups, {r.norad_id: sources[r.norad_id, r.epoch] for r in records})


def read_snapshot(path: Path) -> CatalogSnapshot:
    path = Path(path)
    try:
        raw = path.read_bytes()
        metadata = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))
        if hashlib.sha256(raw).hexdigest() != metadata["sha256"]:
            raise DataSourceError("轨道快照哈希不匹配，请重新获取数据。")
        rows = _rows(raw)
        records = _latest(_validated_records(rows))
        as_utc(datetime.fromisoformat(metadata["fetched_at"]))
        if metadata["record_count"] != len(records) or metadata.get("raw_record_count", len(rows)) != len(rows):
            raise DataSourceError("快照记录数与元数据不匹配。")
        if not isinstance(metadata["source_url"], str) or not metadata["source_url"].startswith("https://"):
            raise DataSourceError("快照缺少 HTTPS 来源 URL。")
        return CatalogSnapshot(records, metadata, path)
    except (OSError, KeyError, ValueError, TypeError) as exc:
        raise DataSourceError(f"无法载入快照 {path.name}: {exc}") from exc


def list_snapshots(directory: Path = SNAPSHOTS, group: str = "stations") -> list[Path]:
    """Only snapshots with provenance; the old documentation sample stays separate."""
    if group not in GROUPS:
        raise DataSourceError("未知的卫星分类。")
    return sorted((p for p in Path(directory).glob(f"{group}_*")
                   if p.suffix in {".csv", ".json"} and not p.name.endswith(".meta.json")
                   and p.with_suffix(".meta.json").exists()), reverse=True)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


urlopen = build_opener(_NoRedirect).open


def _download(url: str, timeout: int = 30) -> bytes:
    try:
        request = Request(url, headers={"User-Agent": "SI507-SatellitePlanner/1.1 (educational; cached requests)",
                                        "Accept-Encoding": "gzip"})
        with urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                raise DataSourceError(f"下载失败，HTTP {response.status}。")
            raw = response.read()
            return gzip.decompress(raw) if response.headers.get("Content-Encoding") == "gzip" else raw
    except (URLError, OSError, EOFError, HTTPException, zlib.error) as exc:
        raise DataSourceError(f"下载失败，请使用已有快照：{exc}") from exc


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(content)
    temporary.replace(path)


def fetch_group(group: str, directory: Path = SNAPSHOTS, now: datetime | None = None) -> CatalogSnapshot:
    """Use a separate two-hour cache for each explicit GP query."""
    now = as_utc(now or datetime.now(UTC))
    existing = list_snapshots(directory, group)
    if existing:
        try:
            previous = read_snapshot(existing[0])
        except DataSourceError:
            previous = None
        if previous and timedelta(0) <= now - previous.fetched_at < CACHE_TTL:
            return previous
    url = GROUP_URLS[group]
    return save_snapshot(_download(url), url, now, directory, group=group)


def fetch_stations(directory: Path = SNAPSHOTS, now: datetime | None = None) -> CatalogSnapshot:
    return fetch_group("stations", directory, now)


def save_snapshot(raw: bytes, source_url: str, fetched_at: datetime, directory: Path = SNAPSHOTS,
                  *, group: str = "stations"):
    """Archive an explicitly retrieved, unmodified response with its provenance."""
    now = as_utc(fetched_at)
    if group not in GROUPS or not source_url.startswith("https://"):
        raise DataSourceError("无效的分类或数据来源。")
    rows = _rows(raw)
    records = _latest(_validated_records(rows))
    fmt = "json" if raw.decode("utf-8-sig").lstrip().startswith("[") else "csv"
    if not records:
        raise DataSourceError("CelesTrak 返回空目录；已有快照未被替换。")
    metadata = {
        "source_url": source_url, "fetched_at": now.isoformat(),
        "sha256": hashlib.sha256(raw).hexdigest(), "record_count": len(records),
        "group": group, "format": fmt, "raw_record_count": len(rows),
        "cleaning": "strict validation; latest epoch per NORAD ID; no skipped rows",
        "epoch_min": min(r.epoch for r in records).isoformat(),
        "epoch_max": max(r.epoch for r in records).isoformat(),
    }
    path = Path(directory) / f"{group}_{now.strftime('%Y%m%dT%H%M%S%fZ')}.{fmt}"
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
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--groups", nargs="+", choices=GROUPS, default=DEFAULT_GROUPS)
    args = parser.parse_args()
    try:
        snapshots = {}
        for group in dict.fromkeys(args.groups):
            snapshot = fetch_group(group)
            snapshots[group] = snapshot
            print(f"{GROUPS[group]}：{len(snapshot.records)} 个目标，{snapshot.path.name}")
        print(f"去重后：{len(merge_catalogs(snapshots).records)} 个目标")
        print(f"Ephemeris: {fetch_ephemeris()}")
    except (DataSourceError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
