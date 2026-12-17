"""DJI SRT, GPX, and GeoJSON track readers."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from droplog2stac.errors import DroplogError
from droplog2stac.timeutil import parse_timestamp
from droplog2stac.trackrows import (
    Parsed,
    Row,
    _comments,
    _defaults,
    _num,
    _point,
    _push,
    _require_rows,
    _unix_utc,
)

_SRT_LAT = re.compile(r"\[latitude:\s*([+-]?\d+(?:\.\d+)?)\]", re.IGNORECASE)
_SRT_LON = re.compile(r"\[long(?:itude|titude):\s*([+-]?\d+(?:\.\d+)?)\]", re.IGNORECASE)
_SRT_REL = re.compile(r"rel_alt:\s*([+-]?\d+(?:\.\d+)?)", re.IGNORECASE)
_SRT_ABS = re.compile(r"abs_alt:\s*([+-]?\d+(?:\.\d+)?)", re.IGNORECASE)
_SRT_BARO = re.compile(r"BAROMETER:\s*([+-]?\d+(?:\.\d+)?)", re.IGNORECASE)
_SRT_GPS = re.compile(
    r"GPS\(\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_SRT_GB = re.compile(
    r"gb_yaw:\s*([+-]?\d+(?:\.\d+)?)\s+gb_pitch:\s*([+-]?\d+(?:\.\d+)?)\s+gb_roll:\s*([+-]?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_SRT_WHEN = re.compile(r"(\d{4})[-.](\d{2})[-.](\d{2})[ T](\d{2}):(\d{2}):(\d{2})(\.\d+)?")
_TIME_KEYS = ("time", "timestamp", "datetime", "when")
_TIMES_KEYS = ("times", "coordtimes", "timestamps", "datetimes")

def _read_srt(text: str, source: Path) -> Parsed:
    metadata = _comments(text)
    _defaults(metadata, "dji-srt", "dji", "DJI SRT telemetry")
    rows: list[tuple[int, Row]] = []
    seen: set[str] = set()
    for lineno, block in _srt_blocks(text):
        where = f"{source}:{lineno}"
        lat, lon, abs_alt = _srt_position(block)
        if lat is None or lon is None:
            continue
        if lat == 0.0 and lon == 0.0:
            continue
        moment = _srt_time(block, where)
        if moment is None:
            raise DroplogError(f"{where}: SRT caption has a position but no absolute timestamp")
        rel = _group_float(_SRT_REL, block)
        if rel is None:
            rel = _group_float(_SRT_BARO, block)
        if abs_alt is None:
            abs_alt = rel if rel is not None else 0.0
        gimbal = _SRT_GB.search(block)
        gimbal_yaw = gimbal_pitch = gimbal_roll = None
        if gimbal is not None:
            gimbal_yaw = float(gimbal.group(1))
            gimbal_pitch = float(gimbal.group(2)) + 90.0
            gimbal_roll = float(gimbal.group(3))
        _push(
            rows,
            seen,
            lineno,
            _point(
                moment,
                lat,
                lon,
                abs_alt,
                rel=rel,
                gimbal_roll=gimbal_roll,
                gimbal_pitch=gimbal_pitch,
                gimbal_yaw=gimbal_yaw,
            ),
        )
    _require_rows(rows, source)
    return metadata, rows


def _srt_position(block: str) -> tuple[float | None, float | None, float | None]:
    lat = _group_float(_SRT_LAT, block)
    lon = _group_float(_SRT_LON, block)
    alt = _group_float(_SRT_ABS, block)
    gps = _SRT_GPS.search(block)
    if lat is None and gps is not None:
        lat = float(gps.group(1))
        lon = float(gps.group(2))
        alt = float(gps.group(3))
    return lat, lon, alt


def _srt_time(block: str, where: str) -> datetime | None:
    match = _SRT_WHEN.search(block)
    if match is None:
        return None
    fraction = match.group(7) or ""
    text = (
        f"{match.group(1)}-{match.group(2)}-{match.group(3)}T"
        f"{match.group(4)}:{match.group(5)}:{match.group(6)}{fraction}"
    )
    return parse_timestamp(text, where=where)


def _srt_blocks(text: str) -> list[tuple[int, str]]:
    blocks: list[tuple[int, str]] = []
    current: list[str] = []
    start = 1
    for lineno, raw in enumerate(text.splitlines(), start=1):
        if raw.strip():
            if not current:
                start = lineno
            current.append(raw)
            continue
        if current:
            blocks.append((start, "\n".join(current)))
            current = []
    if current:
        blocks.append((start, "\n".join(current)))
    return blocks


def _read_gpx(text: str, source: Path) -> Parsed:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise DroplogError(f"{source}: invalid GPX ({exc})") from exc
    namespace = root.tag[root.tag.find("{") : root.tag.find("}") + 1] if root.tag.startswith("{") else ""
    metadata: dict[str, str] = {}
    name = _gpx_child_text(root, namespace, "metadata", "name") or _gpx_child_text(root, namespace, "trk", "name")
    desc = _gpx_child_text(root, namespace, "metadata", "desc")
    if name:
        metadata["name"] = name
    if desc:
        metadata["description"] = desc
    _defaults(metadata, "gpx", "gpx", name or "GPX track")
    points = _gpx_points(root, namespace)
    if not points:
        raise DroplogError(f"{source}: GPX has no track points")
    rows: list[tuple[int, Row]] = []
    seen: set[str] = set()
    for index, point in enumerate(points, start=1):
        where = f"{source}:{index}"
        lat = _num(point.attrib.get("lat", ""), "lat", where)
        lon = _num(point.attrib.get("lon", ""), "lon", where)
        ele = _child_text(point, namespace, "ele")
        if ele is None:
            raise DroplogError(f"{where}: GPX point is missing ele")
        raw_time = _child_text(point, namespace, "time")
        if raw_time is None:
            raise DroplogError(f"{where}: GPX point is missing time")
        _push(rows, seen, index, _point(parse_timestamp(raw_time, where=where), lat, lon, _num(ele, "ele", where)))
    _require_rows(rows, source)
    return metadata, rows


def _gpx_points(root: ET.Element, namespace: str) -> list[ET.Element]:
    points: list[ET.Element] = []
    for track in root.findall(f"{namespace}trk"):
        for segment in track.findall(f"{namespace}trkseg"):
            points.extend(segment.findall(f"{namespace}trkpt"))
    if points:
        return points
    for route in root.findall(f"{namespace}rte"):
        points.extend(route.findall(f"{namespace}rtept"))
    if points:
        return points
    return root.findall(f"{namespace}wpt")


def _read_geojson(text: str, source: Path) -> Parsed:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DroplogError(f"{source}: invalid JSON ({exc.msg})") from exc
    if not isinstance(value, dict):
        raise DroplogError(f"{source}: GeoJSON track must be an object")
    _reject_foreign_crs(value.get("crs"), source)
    metadata: dict[str, str] = {}
    label = value.get("name")
    if isinstance(label, str) and label.strip():
        metadata["name"] = label.strip()
    _defaults(metadata, "geojson", "geojson", metadata.get("name") or "GeoJSON track")
    features = _geojson_features(value, source)
    rows: list[tuple[int, Row]] = []
    seen: set[str] = set()
    for index, feature in enumerate(features, start=1):
        if not isinstance(feature, dict):
            raise DroplogError(f"{source}: GeoJSON feature {index} is not an object")
        _reject_foreign_crs(feature.get("crs"), source)
        geometry = feature.get("geometry", feature)
        raw_properties = feature.get("properties")
        properties = raw_properties if isinstance(raw_properties, dict) else {}
        if not isinstance(geometry, dict):
            raise DroplogError(f"{source}: GeoJSON feature {index} has no geometry")
        props = {str(key).lower(): item for key, item in properties.items()}
        for row in _geojson_rows(geometry, props, source, index):
            _push(rows, seen, index, row)
    _require_rows(rows, source)
    return metadata, rows


def _geojson_features(value: dict[str, object], source: Path) -> list[object]:
    kind = value.get("type")
    if kind == "FeatureCollection":
        features = value.get("features")
        if not isinstance(features, list) or not features:
            raise DroplogError(f"{source}: GeoJSON FeatureCollection has no features")
        return features
    if kind == "Feature":
        return [value]
    if kind in {"LineString", "Point", "MultiPoint"}:
        return [{"type": "Feature", "geometry": value, "properties": value.get("properties") or {}}]
    raise DroplogError(f"{source}: GeoJSON type {kind!r} is not a track")


def _geojson_rows(geometry: dict[str, object], props: dict[str, object], source: Path, index: int) -> list[Row]:
    kind = geometry.get("type")
    coordinates = geometry.get("coordinates")
    where = f"{source}:{index}"
    if kind == "Point":
        return [_geojson_point(coordinates, props, None, where)]
    if kind in {"LineString", "MultiPoint"}:
        if not isinstance(coordinates, list) or not coordinates:
            raise DroplogError(f"{where}: {kind} has no coordinates")
        times = _prop(props, *_TIMES_KEYS)
        if not isinstance(times, list) or len(times) != len(coordinates):
            raise DroplogError(f"{where}: {kind} needs a times array with one value per position")
        return [
            _geojson_point(position, props, times[pos], f"{where}:{pos + 1}")
            for pos, position in enumerate(coordinates)
        ]
    raise DroplogError(f"{where}: GeoJSON geometry {kind!r} is not a track")


def _geojson_point(coordinates: object, props: dict[str, object], when: object, where: str) -> Row:
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        raise DroplogError(f"{where}: GeoJSON position needs longitude and latitude")
    lon = _num(coordinates[0], "longitude", where)
    lat = _num(coordinates[1], "latitude", where)
    alt = None
    if len(coordinates) >= 3 and coordinates[2] not in (None, ""):
        alt = _num(coordinates[2], "altitude", where)
    if alt is None:
        prop_alt = _prop(props, "alt_m", "altitude", "ele", "alt")
        if prop_alt is not None:
            alt = _num(prop_alt, "altitude", where)
    if alt is None:
        alt = 0.0
    rel_value = _prop(props, "rel_alt_m", "agl_m", "rel_alt")
    rel = _num(rel_value, "rel_alt_m", where) if rel_value is not None else None
    moment_value = when if when is not None else _prop(props, *_TIME_KEYS)
    if moment_value is None:
        raise DroplogError(f"{where}: GeoJSON point is missing a time")
    return _point(
        _moment(moment_value, where),
        lat,
        lon,
        alt,
        rel=rel,
        yaw=_optional_prop(props, where, "yaw_deg", "yaw", "heading"),
    )


def _moment(value: object, where: str) -> datetime:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _unix_utc(float(value), where)
    return parse_timestamp(str(value), where=where)


def _reject_foreign_crs(crs: object, source: Path) -> None:
    if crs is None:
        return
    text = json.dumps(crs).upper()
    if "4326" in text or "CRS84" in text:
        return
    raise DroplogError(f"{source}: GeoJSON crs must be CRS84 or EPSG:4326")

def _optional_prop(props: dict[str, object], where: str, *keys: str) -> float | None:
    value = _prop(props, *keys)
    if value is None:
        return None
    return _num(value, keys[0], where)


def _prop(props: dict[str, object], *keys: str) -> object | None:
    for key in keys:
        if key in props and props[key] not in (None, ""):
            return props[key]
    return None

def _group_float(pattern: re.Pattern[str], text: str) -> float | None:
    match = pattern.search(text)
    if match is None:
        return None
    return float(match.group(1))


def _child_text(element: ET.Element, namespace: str, name: str) -> str | None:
    found = element.find(f"{namespace}{name}")
    if found is None or found.text is None:
        return None
    value = found.text.strip()
    return value or None


def _gpx_child_text(root: ET.Element, namespace: str, parent: str, name: str) -> str | None:
    container = root.find(f"{namespace}{parent}")
    if container is None:
        return None
    return _child_text(container, namespace, name)
