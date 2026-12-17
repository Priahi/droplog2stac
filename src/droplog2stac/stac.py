"""STAC 1.0.0 and 1.1.0 Item and Collection builder, plus a structural validator.

Validation checks the core fields from those two versions and the projection
and view fields this package writes. It does not download JSON Schemas.
STAC 1.0 items carry ``proj:epsg``. STAC 1.1 items carry ``proj:code``.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path

from droplog2stac.errors import DroplogError
from droplog2stac.models import CameraModel, Footprint, SyncedCapture
from droplog2stac.timeutil import format_timestamp, parse_timestamp
from droplog2stac.version import __version__

STAC_VERSIONS = ("1.0.0", "1.1.0")
PROJ_EXTENSION = {
    "1.0.0": "https://stac-extensions.github.io/projection/v1.1.0/schema.json",
    "1.1.0": "https://stac-extensions.github.io/projection/v2.0.0/schema.json",
}
VIEW_EXTENSION = "https://stac-extensions.github.io/view/v1.0.0/schema.json"
_ITEM_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_RFC3339 = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)
_BBOX_TOLERANCE = 1e-7


def build_item(
    *,
    item_id: str,
    capture: SyncedCapture,
    footprint: Footprint,
    stac_version: str,
    collection_id: str,
    platform: str,
    camera: CameraModel | None,
    asset_key: str,
    asset_href: str,
    asset_type: str,
    asset_title: str,
) -> dict:
    """Build one STAC Item dict for a synced capture."""
    _check_version(stac_version)
    if capture.match not in {"filename", "time", "telemetry"}:
        raise DroplogError(f"unknown capture match {capture.match!r}")
    geometry = _geometry(item_id, footprint)
    properties = _properties(capture, footprint, platform, camera, stac_version)
    extensions = [PROJ_EXTENSION[stac_version]]
    if any(str(key).startswith("view:") for key in properties):
        extensions.append(VIEW_EXTENSION)
    return {
        "type": "Feature",
        "stac_version": stac_version,
        "stac_extensions": extensions,
        "id": item_id,
        "collection": collection_id,
        "geometry": geometry,
        "bbox": [footprint.bbox[0], footprint.bbox[1], footprint.bbox[2], footprint.bbox[3]],
        "properties": properties,
        "links": [
            {"rel": "self", "href": f"{item_id}.json", "type": "application/geo+json"},
            {"rel": "root", "href": "../collection.json", "type": "application/json"},
            {"rel": "parent", "href": "../collection.json", "type": "application/json"},
            {"rel": "collection", "href": "../collection.json", "type": "application/json"},
        ],
        "assets": {
            asset_key: {
                "href": asset_href,
                "type": asset_type,
                "roles": ["data"] if asset_key == "image" else ["metadata"],
                "title": asset_title,
            }
        },
    }


def build_collection(
    *,
    collection_id: str,
    description: str,
    license_id: str,
    stac_version: str,
    items: list[dict],
    title: str | None,
    source_href: str | None,
    source_type: str | None,
) -> dict:
    """Build a STAC Collection whose extent covers ``items``."""
    _check_version(stac_version)
    if not items:
        raise DroplogError("a collection needs at least one item")
    west = min(item["bbox"][0] for item in items)
    south = min(item["bbox"][1] for item in items)
    east = max(item["bbox"][2] for item in items)
    north = max(item["bbox"][3] for item in items)
    start = min(item["properties"]["datetime"] for item in items)
    end = max(item["properties"]["datetime"] for item in items)
    links: list[dict] = [
        {"rel": "self", "href": "collection.json", "type": "application/json"},
        {"rel": "root", "href": "collection.json", "type": "application/json"},
    ]
    if source_href:
        link: dict = {"rel": "via", "href": source_href, "title": "Source drop log"}
        if source_type:
            link["type"] = source_type
        links.append(link)
    for item in items:
        links.append(
            {
                "rel": "item",
                "href": f"items/{item['id']}.json",
                "type": "application/geo+json",
            }
        )
    collection: dict = {
        "type": "Collection",
        "stac_version": stac_version,
        "id": collection_id,
        "description": description,
        "license": license_id,
        "extent": {
            "spatial": {"bbox": [[west, south, east, north]]},
            "temporal": {"interval": [[start, end]]},
        },
        "links": links,
        "droplog2stac:version": __version__,
    }
    if title:
        collection["title"] = title
    return collection


def validate_item(item: dict, version: str | None = None) -> list[str]:
    """Return structural errors for one STAC Item. An empty list means it passed."""
    if not isinstance(item, dict):
        return ["item is not an object"]
    item_id = item.get("id")
    label = item_id if isinstance(item_id, str) else "item"
    errors: list[str] = []
    expected = version or item.get("stac_version")
    if item.get("type") != "Feature":
        errors.append(f"{label}: type must be Feature")
    item_version = item.get("stac_version")
    if item_version not in STAC_VERSIONS:
        errors.append(f"{label}: stac_version must be 1.0.0 or 1.1.0")
    elif expected not in STAC_VERSIONS:
        errors.append(f"{label}: expected stac_version is not 1.0.0 or 1.1.0")
    elif item_version != expected:
        errors.append(f"{label}: stac_version is {item_version}, expected {expected}")
    if not isinstance(item.get("id"), str) or _ITEM_ID.fullmatch(item["id"]) is None:
        errors.append(f"{label}: id must match {_ITEM_ID.pattern}")
    errors.extend(_geometry_errors(label, item.get("geometry"), item.get("bbox")))
    errors.extend(_property_errors(label, item.get("properties")))
    errors.extend(_link_errors(label, item.get("links")))
    errors.extend(_asset_errors(label, item.get("assets")))
    if isinstance(item_version, str) and item_version in STAC_VERSIONS:
        errors.extend(_extension_errors(label, item, item_version))
    return errors


def validate_collection(collection: dict, items: list[dict], version: str | None = None) -> list[str]:
    """Return structural errors for a Collection and its items' shared extent."""
    if not isinstance(collection, dict):
        return ["collection is not an object"]
    collection_id = collection.get("id")
    label = collection_id if isinstance(collection_id, str) else "collection"
    errors: list[str] = []
    expected = version or collection.get("stac_version")
    if collection.get("type") != "Collection":
        errors.append(f"{label}: type must be Collection")
    coll_version = collection.get("stac_version")
    if coll_version not in STAC_VERSIONS:
        errors.append(f"{label}: stac_version must be 1.0.0 or 1.1.0")
    elif expected not in STAC_VERSIONS:
        errors.append(f"{label}: expected stac_version is not 1.0.0 or 1.1.0")
    elif coll_version != expected:
        errors.append(f"{label}: stac_version is {coll_version}, expected {expected}")
    if not isinstance(collection.get("id"), str) or _ITEM_ID.fullmatch(collection["id"]) is None:
        errors.append(f"{label}: id must match {_ITEM_ID.pattern}")
    description = collection.get("description")
    if not isinstance(description, str) or not description.strip():
        errors.append(f"{label}: description is required")
    license_id = collection.get("license")
    if not isinstance(license_id, str) or not license_id.strip():
        errors.append(f"{label}: license is required")
    errors.extend(_extent_errors(label, collection.get("extent"), items))
    errors.extend(_collection_link_errors(label, collection.get("links"), items))
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            errors.append(f"{label}: item is not an object")
            continue
        item_id = item.get("id")
        if isinstance(item_id, str):
            if item_id in seen:
                errors.append(f"{label}: duplicate item id {item_id}")
            seen.add(item_id)
        if item.get("collection") not in (None, collection.get("id")):
            errors.append(f"{item_id}: collection does not match {collection.get('id')}")
    return errors


def validate_catalog_dir(path: Path | str) -> list[str]:
    """Validate ``collection.json`` and the item files it links."""
    root = Path(path)
    collection_path = root / "collection.json"
    if not collection_path.is_file():
        return [f"missing collection.json in {root}"]
    try:
        collection = json.loads(collection_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"collection.json is not valid JSON ({exc.msg})"]
    except OSError as exc:
        return [f"could not read collection.json: {exc.strerror}"]
    if not isinstance(collection, dict):
        return ["collection.json must be a JSON object"]
    errors: list[str] = []
    items: list[dict] = []
    linked: set[Path] = set()
    for link in collection.get("links") or []:
        if not isinstance(link, dict) or link.get("rel") != "item":
            continue
        href = link.get("href")
        if not isinstance(href, str) or not href:
            errors.append("collection item link is missing href")
            continue
        item_path = root / href
        if not item_path.is_file():
            errors.append(f"missing item file {href}")
            continue
        try:
            item = json.loads(item_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"{href} is not valid JSON ({exc.msg})")
            continue
        if not isinstance(item, dict):
            errors.append(f"{href} must be a JSON object")
            continue
        items.append(item)
        linked.add(item_path.resolve())
    items_dir = root / "items"
    if items_dir.is_dir():
        for extra in sorted(items_dir.glob("*.json")):
            if extra.resolve() not in linked:
                errors.append(f"unlinked item file {extra.name}")
    version = collection.get("stac_version")
    expected = version if isinstance(version, str) else None
    errors.extend(validate_collection(collection, items, expected))
    for item in items:
        errors.extend(validate_item(item, expected))
    return errors


def _geometry(item_id: str, footprint: Footprint) -> dict:
    if footprint.kind == "footprint":
        if not footprint.ring_lonlat:
            raise DroplogError(f"{item_id}: footprint is missing its ring")
        ring = [[lon, lat] for lon, lat in footprint.ring_lonlat]
        return {"type": "Polygon", "coordinates": [ring]}
    if footprint.kind == "point":
        return {"type": "Point", "coordinates": [footprint.longitude, footprint.latitude]}
    raise DroplogError(f"unknown footprint kind {footprint.kind!r}")


def _properties(
    capture: SyncedCapture,
    footprint: Footprint,
    platform: str,
    camera: CameraModel | None,
    stac_version: str,
) -> dict:
    properties: dict = {
        "datetime": format_timestamp(capture.pose.timestamp),
        "platform": platform,
        "droplog:latitude": footprint.latitude,
        "droplog:longitude": footprint.longitude,
        "droplog:altitude_m": round(capture.pose.alt_m, 3),
        "droplog:roll_deg": round(footprint.roll_deg, 6),
        "droplog:pitch_deg": round(footprint.pitch_deg, 6),
        "droplog:yaw_deg": round(footprint.yaw_deg, 6),
        "droplog:off_nadir_deg": round(footprint.off_nadir_deg, 6),
        "droplog:match": capture.match,
        "droplog:clock_offset_s": capture.clock_offset_s,
        "droplog:geometry": footprint.kind,
        "droplog:partial_footprint": footprint.partial,
        "droplog:principal_latitude": footprint.principal_lat,
        "droplog:principal_longitude": footprint.principal_lon,
    }
    if footprint.agl_m is not None:
        properties["droplog:agl_m"] = round(footprint.agl_m, 3)
    if capture.pose.rel_alt_m is not None:
        properties["droplog:rel_altitude_m"] = round(capture.pose.rel_alt_m, 3)
    if footprint.gsd_m is not None:
        properties["gsd"] = round(footprint.gsd_m, 6)
    if camera is not None:
        properties["instruments"] = [camera.id]
    if footprint.azimuth_deg is not None:
        properties["droplog:azimuth_deg"] = round(footprint.azimuth_deg % 360.0, 6)
    if capture.photo_timestamp is not None:
        properties["droplog:photo_timestamp"] = format_timestamp(capture.photo_timestamp)
    if footprint.off_nadir_deg <= 90.0:
        properties["view:off_nadir"] = round(footprint.off_nadir_deg, 6)
        if footprint.azimuth_deg is not None:
            properties["view:azimuth"] = round(footprint.azimuth_deg % 360.0, 6)
    properties.update(_projection_fields(stac_version))
    return properties


def _projection_fields(stac_version: str) -> dict:
    if stac_version == "1.0.0":
        return {"proj:epsg": 4326}
    if stac_version == "1.1.0":
        return {"proj:code": "EPSG:4326"}
    raise DroplogError(f"unsupported STAC version {stac_version}")


def _check_version(stac_version: str) -> None:
    if stac_version not in STAC_VERSIONS:
        raise DroplogError("stac version must be 1.0.0 or 1.1.0")


def _geometry_errors(label: str, geometry: object, bbox: object) -> list[str]:
    errors: list[str] = []
    if geometry is None:
        if bbox is not None:
            errors.append(f"{label}: bbox must be omitted when geometry is null")
        return errors
    if not isinstance(geometry, dict):
        return [f"{label}: geometry must be a GeoJSON geometry"]
    try:
        positions = _positions(geometry)
    except (TypeError, ValueError):
        return [f"{label}: geometry coordinates are not numbers"]
    if positions is None:
        return [f"{label}: geometry type {geometry.get('type')!r} is not supported"]
    if not positions:
        errors.append(f"{label}: geometry has no positions")
    for lon, lat in positions:
        if not _finite(lon) or not _finite(lat):
            errors.append(f"{label}: geometry coordinate is not finite")
            break
        if not -180.0 <= lon <= 180.0 or not -90.0 <= lat <= 90.0:
            errors.append(f"{label}: geometry coordinate is outside WGS84 bounds")
            break
    if geometry.get("type") == "Polygon":
        rings = geometry.get("coordinates")
        if not isinstance(rings, list) or not rings or not isinstance(rings[0], list) or len(rings[0]) < 4:
            errors.append(f"{label}: polygon ring must have at least four positions")
        elif rings[0][0] != rings[0][-1]:
            errors.append(f"{label}: polygon ring is not closed")
    if not isinstance(bbox, list) or len(bbox) not in {4, 6} or not all(_finite(value) for value in bbox):
        errors.append(f"{label}: bbox must be four or six finite numbers")
        return errors
    west, south, east, north = bbox[:4]
    if west > east or south > north:
        errors.append(f"{label}: bbox min is greater than bbox max")
        return errors
    if positions:
        min_lon = min(lon for lon, _ in positions)
        min_lat = min(lat for _, lat in positions)
        max_lon = max(lon for lon, _ in positions)
        max_lat = max(lat for _, lat in positions)
        if (
            west > min_lon + _BBOX_TOLERANCE
            or south > min_lat + _BBOX_TOLERANCE
            or east < max_lon - _BBOX_TOLERANCE
            or north < max_lat - _BBOX_TOLERANCE
        ):
            errors.append(f"{label}: bbox does not cover the geometry")
        if (
            min_lon - west > 1e-4
            or min_lat - south > 1e-4
            or east - max_lon > 1e-4
            or north - max_lat > 1e-4
        ):
            errors.append(f"{label}: bbox is looser than the geometry")
    return errors


def _positions(geometry: dict) -> list[tuple[float, float]] | None:
    kind = geometry.get("type")
    coords = geometry.get("coordinates")
    if kind == "Point" and isinstance(coords, list) and len(coords) >= 2:
        return [(float(coords[0]), float(coords[1]))]
    if kind == "Polygon" and isinstance(coords, list):
        return _pairs(coords)
    if kind == "MultiPolygon" and isinstance(coords, list):
        collected: list[tuple[float, float]] = []
        for polygon in coords:
            pairs = _pairs(polygon)
            if pairs is None:
                return None
            collected.extend(pairs)
        return collected
    if kind == "LineString" and isinstance(coords, list):
        return _pair_list(coords)
    return None


def _pairs(rings: list) -> list[tuple[float, float]] | None:
    collected: list[tuple[float, float]] = []
    for ring in rings:
        pairs = _pair_list(ring)
        if pairs is None:
            return None
        collected.extend(pairs)
    return collected


def _pair_list(coords: object) -> list[tuple[float, float]] | None:
    if not isinstance(coords, list):
        return None
    pairs: list[tuple[float, float]] = []
    for position in coords:
        if not isinstance(position, list) or len(position) < 2:
            return None
        try:
            pairs.append((float(position[0]), float(position[1])))
        except (TypeError, ValueError):
            return None
    return pairs


def _property_errors(label: str, properties: object) -> list[str]:
    if not isinstance(properties, dict):
        return [f"{label}: properties must be an object"]
    if "datetime" not in properties:
        return [f"{label}: properties.datetime is required"]
    moment = properties["datetime"]
    if moment is None:
        errors = []
        for key in ("start_datetime", "end_datetime"):
            if not _is_timestamp(properties.get(key)):
                errors.append(f"{label}: properties.{key} is required when datetime is null")
        return errors
    if not _is_timestamp(moment):
        return [f"{label}: properties.datetime is not RFC 3339"]
    return []


def _link_errors(label: str, links: object) -> list[str]:
    if not isinstance(links, list):
        return [f"{label}: links must be an array"]
    errors: list[str] = []
    for link in links:
        if not isinstance(link, dict):
            errors.append(f"{label}: link must be an object")
            continue
        if not isinstance(link.get("rel"), str) or not link["rel"]:
            errors.append(f"{label}: link.rel must be a string")
        if not isinstance(link.get("href"), str) or not link["href"]:
            errors.append(f"{label}: link.href must be a string")
    return errors


def _asset_errors(label: str, assets: object) -> list[str]:
    if not isinstance(assets, dict) or not assets:
        return [f"{label}: assets must be a non-empty object"]
    errors: list[str] = []
    for key, asset in assets.items():
        if not isinstance(asset, dict):
            errors.append(f"{label}: asset {key} must be an object")
            continue
        href = asset.get("href")
        if not isinstance(href, str) or not href:
            errors.append(f"{label}: asset {key} href must be a string")
    return errors


def _extension_errors(label: str, item: dict, version: str) -> list[str]:
    extensions = item.get("stac_extensions") or []
    if not isinstance(extensions, list):
        return [f"{label}: stac_extensions must be an array"]
    properties = item.get("properties")
    if not isinstance(properties, dict):
        return []
    errors: list[str] = []
    uses_proj = any(isinstance(entry, str) and "projection" in entry for entry in extensions)
    if uses_proj and version == "1.0.0":
        if not isinstance(properties.get("proj:epsg"), int):
            errors.append(f"{label}: STAC 1.0 projection items require proj:epsg")
        if "proj:code" in properties:
            errors.append(f"{label}: STAC 1.0 items use proj:epsg, not proj:code")
    if uses_proj and version == "1.1.0":
        if not isinstance(properties.get("proj:code"), str) or not properties["proj:code"]:
            errors.append(f"{label}: STAC 1.1 projection items require proj:code")
        if "proj:epsg" in properties:
            errors.append(f"{label}: STAC 1.1 items use proj:code, not proj:epsg")
    off_nadir = properties.get("view:off_nadir")
    if off_nadir is not None and (not _finite(off_nadir) or not 0.0 <= float(off_nadir) <= 90.0):
        errors.append(f"{label}: view:off_nadir must be between 0 and 90")
    azimuth = properties.get("view:azimuth")
    if azimuth is not None and (not _finite(azimuth) or not 0.0 <= float(azimuth) <= 360.0):
        errors.append(f"{label}: view:azimuth must be between 0 and 360")
    return errors


def _extent_errors(label: str, extent: object, items: list[dict]) -> list[str]:
    if not isinstance(extent, dict):
        return [f"{label}: extent is required"]
    errors: list[str] = []
    spatial = extent.get("spatial")
    temporal = extent.get("temporal")
    boxes = spatial.get("bbox") if isinstance(spatial, dict) else None
    intervals = temporal.get("interval") if isinstance(temporal, dict) else None
    if not isinstance(boxes, list) or not boxes:
        errors.append(f"{label}: extent.spatial.bbox is required")
        boxes = []
    parsed_boxes: list[list[float]] = []
    for box in boxes:
        if not isinstance(box, list) or len(box) not in {4, 6} or not all(_finite(value) for value in box):
            errors.append(f"{label}: extent bbox must be four or six finite numbers")
            continue
        parsed_boxes.append([float(value) for value in box[:4]])
    if not isinstance(intervals, list) or not intervals:
        errors.append(f"{label}: extent.temporal.interval is required")
        intervals = []
    parsed_intervals: list[tuple[datetime | None, datetime | None]] = []
    for interval in intervals:
        if not isinstance(interval, list) or len(interval) != 2:
            errors.append(f"{label}: temporal interval must be a start/end pair")
            continue
        for endpoint in interval:
            problem = _time_error(label, endpoint)
            if problem:
                errors.append(problem)
        parsed_intervals.append((_optional_time(label, interval[0]), _optional_time(label, interval[1])))
    for item in items:
        if not isinstance(item, dict):
            continue
        bbox = item.get("bbox")
        if isinstance(bbox, list) and len(bbox) >= 4 and parsed_boxes:
            if not any(_covers(box, bbox) for box in parsed_boxes):
                errors.append(f"{item.get('id')}: outside the collection spatial extent")
        moment = _item_time(item)
        if moment is not None and parsed_intervals:
            if not any(_in_interval(moment, interval) for interval in parsed_intervals):
                errors.append(f"{item.get('id')}: outside the collection temporal extent")
    return errors


def _collection_link_errors(label: str, links: object, items: list[dict]) -> list[str]:
    if not isinstance(links, list):
        return [f"{label}: links must be an array"]
    errors = _link_errors(label, links)
    hrefs = [link.get("href") for link in links if isinstance(link, dict) and link.get("rel") == "item"]
    if len(hrefs) != len(items):
        errors.append(f"{label}: expected {len(items)} item links, found {len(hrefs)}")
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        expected = f"items/{item['id']}.json"
        if expected not in hrefs:
            errors.append(f"{label}: missing item link {expected}")
    return errors


def _covers(outer: list[float], inner: list) -> bool:
    try:
        west, south, east, north = (float(value) for value in inner[:4])
    except (TypeError, ValueError):
        return False
    return (
        outer[0] <= west + _BBOX_TOLERANCE
        and outer[1] <= south + _BBOX_TOLERANCE
        and outer[2] >= east - _BBOX_TOLERANCE
        and outer[3] >= north - _BBOX_TOLERANCE
    )


def _item_time(item: dict) -> datetime | None:
    properties = item.get("properties")
    if not isinstance(properties, dict):
        return None
    value = properties.get("datetime")
    if not isinstance(value, str):
        return None
    try:
        return parse_timestamp(value, where=str(item.get("id", "item")))
    except DroplogError:
        return None


def _time_error(label: str, value: object) -> str | None:
    if value is None or _is_timestamp(value):
        return None
    return f"{label}: temporal endpoint is not RFC 3339"


def _optional_time(label: str, value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    try:
        return parse_timestamp(value, where=label)
    except DroplogError:
        return None


def _in_interval(moment: datetime, interval: tuple[datetime | None, datetime | None]) -> bool:
    start, end = interval
    if start is not None and moment < start:
        return False
    if end is not None and moment > end:
        return False
    return True


def _is_timestamp(value: object) -> bool:
    return isinstance(value, str) and _RFC3339.fullmatch(value) is not None


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
