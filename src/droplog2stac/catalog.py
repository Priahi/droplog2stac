"""Build a STAC catalog, GeoJSON feature collection, GeoParquet file, and ODM geo.txt."""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

from droplog2stac.camera import load_camera
from droplog2stac.errors import DroplogError
from droplog2stac.geometry import derive_footprint
from droplog2stac.geoparquet import write_geoparquet
from droplog2stac.models import CameraModel, Footprint, SyncedCapture
from droplog2stac.parser import parse_log
from droplog2stac.photos import discover_images
from droplog2stac.stac import (
    STAC_VERSIONS,
    build_collection,
    build_item,
    validate_collection,
    validate_item,
)
from droplog2stac.sync import sync_captures
from droplog2stac.wkb import geometry_wkb

_ITEM_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".json": "application/json",
    ".csv": "text/csv",
    ".dlog": "text/csv",
    ".txt": "text/csv",
    ".jsonl": "application/x-ndjson",
    ".ndjson": "application/x-ndjson",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".gpx": "application/gpx+xml",
    ".geojson": "application/geo+json",
    ".srt": "application/x-subrip",
}


@dataclass(frozen=True)
class BuildResult:
    """Paths written by :func:`build_catalog`."""

    out_dir: Path
    collection_path: Path
    geoparquet_path: Path
    geojson_path: Path
    odm_path: Path
    item_paths: tuple[Path, ...]
    item_count: int
    stac_version: str
    collection_id: str
    source_format: str


def build_catalog(
    log_path: Path | str,
    out_dir: Path | str,
    *,
    photos: Path | str | None = None,
    camera_path: Path | str | None = None,
    stac_version: str = "1.1.0",
    collection_id: str = "flight",
    ground_elevation_m: float | None = None,
    clock_offset_s: float | None = None,
    max_delta_s: float = 2.0,
    max_gap_s: float = 5.0,
    license_id: str = "proprietary",
    title: str | None = None,
    platform: str | None = None,
) -> BuildResult:
    """Convert one flight log into a catalog directory."""
    if stac_version not in STAC_VERSIONS:
        raise DroplogError("stac version must be 1.0.0 or 1.1.0")
    if _ITEM_ID.fullmatch(collection_id) is None:
        raise DroplogError(f"collection id {collection_id!r} must match {_ITEM_ID.pattern}")
    if not str(license_id).strip():
        raise DroplogError("license is empty")
    source = Path(log_path)
    log = parse_log(source)
    camera = load_camera(camera_path) if camera_path else None
    images = discover_images(photos) if photos else None
    captures = sync_captures(
        log,
        images,
        clock_offset_s=clock_offset_s,
        max_delta_s=max_delta_s,
        max_gap_s=max_gap_s,
    )
    ground = _ground_elevation(ground_elevation_m, log.metadata, log.source)
    platform_name = (platform or log.metadata.get("platform") or "unknown").strip() or "unknown"
    description = (log.metadata.get("description") or "Captures converted from a drop log.").strip()
    destination = Path(out_dir)
    items_dir = destination / "items"
    prepared = _prepare_items(
        captures,
        camera,
        ground,
        stac_version,
        collection_id,
        platform_name,
        source,
        items_dir,
    )
    items = [entry[0] for entry in prepared]
    collection = build_collection(
        collection_id=collection_id,
        description=description,
        license_id=license_id.strip(),
        stac_version=stac_version,
        items=items,
        title=title,
        source_href=relative_href(source, destination),
        source_type=media_type(source.name),
    )
    source_format = log.metadata.get("source_format") or "drop-log"
    collection["droplog2stac:sample_count"] = len(log.samples)
    collection["droplog2stac:source_format"] = source_format
    errors: list[str] = []
    for item in items:
        errors.extend(validate_item(item, stac_version))
    errors.extend(validate_collection(collection, items, stac_version))
    if errors:
        raise DroplogError("catalog failed STAC validation:\n" + "\n".join(errors))
    return _write(
        destination,
        items_dir,
        collection,
        prepared,
        stac_version,
        collection_id,
        platform_name,
        source_format,
    )


def relative_href(target: Path, start: Path) -> str:
    """POSIX path of ``target`` relative to ``start``."""
    try:
        relative = os.path.relpath(Path(target).resolve(), Path(start).resolve())
    except ValueError:
        relative = Path(target).name
    return Path(relative).as_posix()


def media_type(name: str) -> str:
    """Media type for a filename suffix this package writes or reads."""
    return _MEDIA_TYPES.get(Path(name).suffix.lower(), "application/octet-stream")


def _prepare_items(
    captures: list[SyncedCapture],
    camera: CameraModel | None,
    ground: float | None,
    stac_version: str,
    collection_id: str,
    platform_name: str,
    log_path: Path,
    items_dir: Path,
) -> list[tuple[dict, Footprint, SyncedCapture, str]]:
    used: dict[str, int] = {}
    prepared: list[tuple[dict, Footprint, SyncedCapture, str]] = []
    for index, capture in enumerate(captures, start=1):
        footprint = derive_footprint(capture.pose, camera, ground)
        item_id = _item_id(capture, index, used)
        asset_key, asset_href, asset_type, asset_title = _asset(capture, log_path, items_dir)
        item = build_item(
            item_id=item_id,
            capture=capture,
            footprint=footprint,
            stac_version=stac_version,
            collection_id=collection_id,
            platform=platform_name,
            camera=camera,
            asset_key=asset_key,
            asset_href=asset_href,
            asset_type=asset_type,
            asset_title=asset_title,
        )
        prepared.append((item, footprint, capture, asset_href))
    return prepared


def _write(
    destination: Path,
    items_dir: Path,
    collection: dict,
    prepared: list[tuple[dict, Footprint, SyncedCapture, str]],
    stac_version: str,
    collection_id: str,
    platform_name: str,
    source_format: str,
) -> BuildResult:
    destination.mkdir(parents=True, exist_ok=True)
    items_dir.mkdir(parents=True, exist_ok=True)
    item_paths: list[Path] = []
    for item, _, _, _ in prepared:
        path = items_dir / f"{item['id']}.json"
        _dump(path, item)
        item_paths.append(path)
    keep = {path.name for path in item_paths}
    for stale in items_dir.glob("*.json"):
        if stale.name not in keep:
            stale.unlink()
    collection_path = destination / "collection.json"
    geojson_path = destination / "catalog.geojson"
    geoparquet_path = destination / "catalog.parquet"
    odm_path = destination / "odm" / "geo.txt"
    _dump(collection_path, collection)
    _dump(geojson_path, {"type": "FeatureCollection", "features": [item for item, _, _, _ in prepared]})
    write_geoparquet(
        geoparquet_path,
        [
            _parquet_row(item, footprint, capture, asset_href, stac_version, collection_id, platform_name)
            for item, footprint, capture, asset_href in prepared
        ],
    )
    _write_odm(odm_path, prepared)
    return BuildResult(
        out_dir=destination,
        collection_path=collection_path,
        geoparquet_path=geoparquet_path,
        geojson_path=geojson_path,
        odm_path=odm_path,
        item_paths=tuple(item_paths),
        item_count=len(item_paths),
        stac_version=stac_version,
        collection_id=collection_id,
        source_format=source_format,
    )


def _parquet_row(
    item: dict,
    footprint: Footprint,
    capture: SyncedCapture,
    asset_href: str,
    stac_version: str,
    collection_id: str,
    platform_name: str,
) -> dict:
    bbox = item["bbox"]
    return {
        "id": item["id"],
        "datetime": capture.pose.timestamp,
        "geometry": geometry_wkb(item["geometry"]),
        "bbox_west": float(bbox[0]),
        "bbox_south": float(bbox[1]),
        "bbox_east": float(bbox[2]),
        "bbox_north": float(bbox[3]),
        "latitude": footprint.latitude,
        "longitude": footprint.longitude,
        "altitude_m": capture.pose.alt_m,
        "rel_altitude_m": capture.pose.rel_alt_m,
        "roll_deg": footprint.roll_deg,
        "pitch_deg": footprint.pitch_deg,
        "yaw_deg": footprint.yaw_deg,
        "off_nadir_deg": footprint.off_nadir_deg,
        "azimuth_deg": footprint.azimuth_deg,
        "gsd_m": footprint.gsd_m,
        "platform": platform_name,
        "asset_href": asset_href,
        "stac_version": stac_version,
        "geometry_kind": footprint.kind,
        "partial_footprint": footprint.partial,
        "collection": collection_id,
    }


def _write_odm(path: Path, prepared: list[tuple[dict, Footprint, SyncedCapture, str]]) -> None:
    lines = ["EPSG:4326"]
    for item, footprint, capture, _href in prepared:
        name = capture.filename or f"{item['id']}.jpg"
        token = "_".join(name.split())
        lines.append(
            f"{token} {footprint.longitude:.8f} {footprint.latitude:.8f} "
            f"{capture.pose.alt_m:.3f} {footprint.yaw_deg:.4f} "
            f"{footprint.pitch_deg:.4f} {footprint.roll_deg:.4f}"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _asset(capture: SyncedCapture, log_path: Path, items_dir: Path) -> tuple[str, str, str, str]:
    if capture.filename:
        if capture.source_path is not None:
            href = relative_href(capture.source_path, items_dir)
        else:
            href = Path(capture.filename).as_posix()
        return "image", href, media_type(capture.filename), Path(capture.filename).name
    href = relative_href(log_path, items_dir) if log_path.exists() else Path(log_path).name
    return "telemetry", href, media_type(log_path.name), Path(log_path).name


def _item_id(capture: SyncedCapture, index: int, used: dict[str, int]) -> str:
    if capture.filename:
        base = Path(capture.filename).stem
    else:
        base = f"capture-{index:04d}"
    base = re.sub(r"[^A-Za-z0-9_.-]+", "-", base).strip("-.")
    if not base or not base[0].isalnum():
        base = f"capture-{index:04d}"
    base = base[:120]
    count = used.get(base, 0) + 1
    used[base] = count
    ident = base if count == 1 else f"{base}-{count}"
    if _ITEM_ID.fullmatch(ident) is None:
        raise DroplogError(f"could not build a STAC id from {capture.filename!r}")
    return ident


def _ground_elevation(given: float | None, metadata: dict[str, str], source: str) -> float | None:
    if given is not None:
        if not math.isfinite(given):
            raise DroplogError("ground elevation is not finite")
        return given
    raw = metadata.get("ground_elevation_m")
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise DroplogError(f"{source}: ground_elevation_m is not a number") from exc
    if not math.isfinite(value):
        raise DroplogError(f"{source}: ground_elevation_m is not finite")
    return value


def _dump(path: Path, payload: dict) -> None:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )


__all__ = ["BuildResult", "build_catalog"]
