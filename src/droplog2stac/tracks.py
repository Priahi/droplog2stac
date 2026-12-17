"""Readers for PX4, ArduPilot, DJI, GPX, and GeoJSON tracks.

Each reader returns drop-log rows (``timestamp``, ``lat``, ``lon``, ``alt_m``,
and optional attitude) plus metadata. :func:`droplog2stac.parser.parse_log`
is the public entry point.

PX4 ``vehicle_gps_position`` CSV uses ``time_utc_usec``. Latitude and longitude
are 1e7 degrees, and altitude is millimetres, when those angles fall outside
the degree range. ``heading`` and ``cog_rad`` are radians unless the magnitude
is already in degrees. A ``vehicle_global_position`` CSV with decimal degrees
needs a ``# time_utc:`` comment: ``timestamp`` is microseconds since that instant.

ArduPilot GPS CSV uses ``TimeUS``, ``GWk``, ``GMS``, ``Lat``, and ``Lng``.
``GWk`` plus ``GMS`` is GPS week and milliseconds of week. UTC is GPS time minus
the leap seconds in effect at that week (the table below runs through
2017-01-01, 18 seconds). ``Alt`` is metres. A yaw larger than 360 is
centi-degrees. Rows with ``Status`` below 2 are not fixes and are skipped.

DJI SRT captions and DJI CSV exports use DJI gimbal pitch: 0 is the horizon
and -90 is nadir. The stored gimbal pitch is the body angle used everywhere
else in this package, where 0 is nadir. SRT timestamps are read as UTC. Frames
with latitude and longitude both at 0 are dropped.

GPX and GeoJSON Point, LineString, and MultiPoint tracks need a time on every
position. GPX ``ele`` and a GeoJSON Z value are altitude in metres.

A continuous track of 32 samples or fewer becomes one capture per sample.
Longer tracks keep the first and last sample, one sample each second, and the
latitude and longitude extremes. The other samples stay on the log for photo
sync. A later row with the same timestamp is dropped.
"""

from __future__ import annotations

import csv
import math
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from droplog2stac.errors import DroplogError
from droplog2stac.models import TelemetrySample
from droplog2stac.timeutil import parse_timestamp
from droplog2stac.track_geo import _read_geojson, _read_gpx, _read_srt
from droplog2stac.trackrows import Parsed, Row, _comments, _defaults, _num, _point, _push, _require_rows, _unix_utc

_GPS_EPOCH = datetime(1980, 1, 6, tzinfo=timezone.utc)
# (UTC instant the new offset takes effect, GPS minus UTC).
_LEAP_SECONDS: tuple[tuple[datetime, int], ...] = (
    (datetime(1981, 7, 1, tzinfo=timezone.utc), 1),
    (datetime(1982, 7, 1, tzinfo=timezone.utc), 2),
    (datetime(1983, 7, 1, tzinfo=timezone.utc), 3),
    (datetime(1985, 7, 1, tzinfo=timezone.utc), 4),
    (datetime(1988, 1, 1, tzinfo=timezone.utc), 5),
    (datetime(1990, 1, 1, tzinfo=timezone.utc), 6),
    (datetime(1991, 1, 1, tzinfo=timezone.utc), 7),
    (datetime(1992, 7, 1, tzinfo=timezone.utc), 8),
    (datetime(1993, 7, 1, tzinfo=timezone.utc), 9),
    (datetime(1994, 7, 1, tzinfo=timezone.utc), 10),
    (datetime(1996, 1, 1, tzinfo=timezone.utc), 11),
    (datetime(1997, 7, 1, tzinfo=timezone.utc), 12),
    (datetime(1999, 1, 1, tzinfo=timezone.utc), 13),
    (datetime(2006, 1, 1, tzinfo=timezone.utc), 14),
    (datetime(2009, 1, 1, tzinfo=timezone.utc), 15),
    (datetime(2012, 7, 1, tzinfo=timezone.utc), 16),
    (datetime(2015, 7, 1, tzinfo=timezone.utc), 17),
    (datetime(2017, 1, 1, tzinfo=timezone.utc), 18),
)
_KEEP_ALL = 32
_INTERVAL_S = 1.0
_FOOT_M = 0.3048
_NATIVE_TIME = ("timestamp", "timestamputc", "time", "datetime", "utc")
_LAT = ("latitude", "lat", "osdlatitude", "osdlat")
_LON = ("longitude", "longtitude", "lon", "lng", "osdlongitude", "osdlongtitude", "osdlng", "osdlon")
_TIME = (
    "datetimeutc",
    "datetime",
    "timestamputc",
    "timestamp",
    "timeutc",
    "time",
    "customupdatetimeutc",
    "customupdatetime",
    "updatetimeutc",
    "updatetime",
)
_REL_M = (
    "relaltm",
    "relalt",
    "heightabovetakeoffmeters",
    "heightabovetakeoff",
    "osdheightm",
    "heightm",
    "aglm",
)
_REL_FT = ("heightabovetakeofffeet", "osdheightft", "heightft")
_ABS_M = (
    "altm",
    "absaltm",
    "altitudeabovesealevelmeters",
    "altitude",
    "alt",
    "osdaltitudem",
    "altitudem",
)
_ABS_FT = ("altitudeabovesealevelfeet", "osdaltitudeft", "altitudeft")
_GIMBAL_YAW = ("gimbalyawdeg", "gimbalyaw", "gimbalheadingdegrees", "gimbalheading", "gbyaw")
_GIMBAL_PITCH = ("gimbalpitchdeg", "gimbalpitchdegrees", "gimbalpitch", "gbpitch")
_GIMBAL_ROLL = ("gimbalrolldeg", "gimbalrolldegrees", "gimbalroll", "gbroll")
_YAW = ("yawdeg", "yaw", "headingdeg", "heading", "compassheadingdegrees", "compassheading")
_PITCH = ("pitchdeg", "pitchdegrees", "pitch")
_ROLL = ("rolldeg", "rolldegrees", "roll")
_DJI_MARKERS = frozenset(
    {
        *_REL_M,
        *_REL_FT,
        "osdlatitude",
        "osdlongitude",
        "osdlongtitude",
        "altitudeabovesealevelmeters",
        "altitudeabovesealevelfeet",
        "datetimeutc",
        "gimbalpitch",
        "gimbalpitchdegrees",
        "gimbalheading",
        "gimbalheadingdegrees",
    }
)

Record = dict[str, str]
Reader = Callable[[str, Path], Parsed]


def detect_track_format(path: Path, text: str) -> str | None:
    """Return a track format id, or None when ``parse_log`` should use a drop log."""
    suffix = path.suffix.lower()
    if suffix in {".jsonl", ".ndjson"}:
        return None
    if suffix == ".gpx" or _looks_like_gpx(text):
        return "gpx"
    if suffix == ".srt" or _looks_like_srt(text):
        return "srt"
    if suffix == ".geojson" or (suffix != ".json" and _looks_like_geojson(text)):
        return "geojson"
    if suffix == ".json":
        return "geojson" if _looks_like_geojson(text) else None
    sniffed = _csv_header(text)
    if sniffed is None:
        return None
    primary, aliases, first = sniffed
    return _classify_csv(path, primary, aliases, first, text)


def read_track(kind: str, text: str, source: Path) -> Parsed:
    """Parse one detected track format."""
    readers: dict[str, Reader] = {
        "px4-gps": _read_px4_gps,
        "px4-global": _read_px4_global,
        "ardupilot-gps": _read_ardupilot,
        "dji-csv": _read_dji_csv,
        "srt": _read_srt,
        "gpx": _read_gpx,
        "geojson": _read_geojson,
    }
    try:
        reader = readers[kind]
    except KeyError as exc:
        raise DroplogError(f"{source}: unsupported track format {kind}") from exc
    return reader(text, source)


def apply_track_captures(samples: list[TelemetrySample]) -> list[TelemetrySample]:
    """Mark which samples of a continuous track become STAC items."""
    if len(samples) <= _KEEP_ALL:
        return [replace(sample, capture=True) for sample in samples]
    keep = _keep_indexes(samples)
    marked: list[TelemetrySample] = []
    for index, sample in enumerate(samples):
        capture = index in keep or sample.photo is not None or sample.capture
        marked.append(replace(sample, capture=capture))
    return marked


def _keep_indexes(samples: list[TelemetrySample]) -> set[int]:
    last = len(samples) - 1
    keep = {0, last, _extreme(samples, "lat", choose_max=False), _extreme(samples, "lat", choose_max=True)}
    keep.add(_extreme(samples, "lon", choose_max=False))
    keep.add(_extreme(samples, "lon", choose_max=True))
    anchor = samples[0].timestamp
    for index, sample in enumerate(samples):
        if (sample.timestamp - anchor).total_seconds() >= _INTERVAL_S:
            keep.add(index)
            anchor = sample.timestamp
    return keep


def _extreme(samples: list[TelemetrySample], name: str, *, choose_max: bool) -> int:
    best = 0
    best_value = _coord(samples[0], name)
    for index, sample in enumerate(samples[1:], start=1):
        value = _coord(sample, name)
        if choose_max and value > best_value:
            best = index
            best_value = value
        elif not choose_max and value < best_value:
            best = index
            best_value = value
    return best


def _coord(sample: TelemetrySample, name: str) -> float:
    if name == "lat":
        return sample.lat
    if name == "lon":
        return sample.lon
    raise DroplogError(f"unknown track coordinate {name}")


def _classify_csv(
    path: Path,
    header: list[str],
    names: set[str],
    first: list[str],
    text: str,
) -> str | None:
    if {"timeutcusec", "lat", "lon"} <= names:
        return "px4-gps"
    if "timeus" in names and "lat" in names and ("lng" in names or "lon" in names):
        if "gwk" not in names:
            raise DroplogError(f"{path}: ArduPilot GPS CSV needs a GWk column to place samples on UTC")
        return "ardupilot-gps"
    if _is_dji(names):
        return "dji-csv"
    time_name = next((name for name in _NATIVE_TIME if name in header), None)
    if time_name is None or not first:
        return None
    token = _cell(header, first, time_name)
    if not _is_number(token):
        return None
    if time_name == "timestamp" and {"lat", "lon", "alt"} <= names and _has_time_utc(text):
        return "px4-global"
    raise DroplogError(
        f"{path}: timestamp {token} is numeric and has no UTC anchor. "
        "Use an ISO-8601 timestamp, a time_utc_usec column, or a '# time_utc:' comment "
        "whose value is the UTC time of timestamp 0 (timestamp is microseconds)."
    )


def _is_dji(names: set[str]) -> bool:
    if not (set(_LAT) & names and set(_LON) & names and set(_TIME) & names):
        return False
    if not (names & _DJI_MARKERS):
        return False
    native_time = bool(set(_NATIVE_TIME) & names)
    native_alt = bool({"alt", "altm", "altitude"} & names)
    if native_time and native_alt and "datetimeutc" not in names and "osdlatitude" not in names:
        return False
    return True


def _read_px4_gps(text: str, source: Path) -> Parsed:
    metadata, records = _csv_records(text, source)
    _defaults(metadata, "px4-gps", "px4", "PX4 vehicle_gps_position CSV")
    rows: list[tuple[int, Row]] = []
    seen: set[str] = set()
    for lineno, record in records:
        where = f"{source}:{lineno}"
        if _skipped_fix(record, minimum=2):
            continue
        lat = _num(record.get("lat", ""), "lat", where)
        lon = _num(record.get("lon", ""), "lon", where)
        alt = _num(record.get("alt", ""), "alt", where)
        if abs(lat) > 180.0 or abs(lon) > 180.0:
            lat, lon, alt = lat / 1e7, lon / 1e7, alt / 1000.0
        moment = _unix_utc(_num(record.get("timeutcusec", ""), "time_utc_usec", where), where)
        _push(
            rows,
            seen,
            lineno,
            _point(moment, lat, lon, alt, rel=_px4_agl(record, where), yaw=_px4_yaw(record, where)),
        )
    _require_rows(rows, source)
    return metadata, rows


def _read_px4_global(text: str, source: Path) -> Parsed:
    metadata, records = _csv_records(text, source)
    origin_text = metadata.get("time_utc", "")
    if not origin_text:
        raise DroplogError(f"{source}: px4 global position CSV needs a # time_utc: comment")
    origin = parse_timestamp(origin_text, where=f"{source} time_utc")
    _defaults(metadata, "px4-global", "px4", "PX4 vehicle_global_position CSV")
    rows: list[tuple[int, Row]] = []
    seen: set[str] = set()
    for lineno, record in records:
        where = f"{source}:{lineno}"
        micros = _num(record.get("timestamp", ""), "timestamp", where)
        moment = origin + timedelta(seconds=micros / 1_000_000.0)
        lat = _num(record.get("lat", ""), "lat", where)
        lon = _num(record.get("lon", ""), "lon", where)
        alt = _num(record.get("alt", ""), "alt", where)
        _push(
            rows,
            seen,
            lineno,
            _point(moment, lat, lon, alt, rel=_px4_agl(record, where), yaw=_px4_yaw(record, where)),
        )
    _require_rows(rows, source)
    return metadata, rows


def _px4_agl(record: Record, where: str) -> float | None:
    raw = record.get("distbottom", "").strip()
    if not raw:
        return None
    return _num(raw, "dist_bottom", where)


def _px4_yaw(record: Record, where: str) -> float | None:
    for name in ("heading", "cograd", "yaw"):
        raw = record.get(name, "").strip()
        if raw:
            return _radians_column(_num(raw, name, where))
    return None


def _read_ardupilot(text: str, source: Path) -> Parsed:
    metadata, records = _csv_records(text, source)
    _defaults(metadata, "ardupilot-gps", "ardupilot", "ArduPilot GPS CSV")
    rows: list[tuple[int, Row]] = []
    seen: set[str] = set()
    for lineno, record in records:
        where = f"{source}:{lineno}"
        if _skipped_fix(record, minimum=2):
            continue
        week = int(_num(record.get("gwk", ""), "GWk", where))
        millis = int(round(_num(record.get("gms", ""), "GMS", where)))
        if week < 0 or not 0 <= millis <= 604_801_000:
            raise DroplogError(f"{where}: GPS week {week} and GMS {millis} are out of range")
        lat = _num(record.get("lat", ""), "Lat", where)
        lon = _num(_first(record, "lng", "lon"), "Lng", where)
        alt = _num(record.get("alt", ""), "Alt", where)
        rel = _optional_num(record, "ralt", "RAlt", where)
        yaw = _optional_num(record, "yaw", "Yaw", where)
        if yaw is None:
            yaw = _optional_num(record, "gcrs", "GCrs", where)
        if yaw is not None and abs(yaw) > 360.0:
            yaw = yaw / 100.0
        if abs(lat) > 180.0 or abs(lon) > 180.0:
            lat, lon = lat / 1e7, lon / 1e7
        _push(
            rows,
            seen,
            lineno,
            _point(_gps_to_utc(week, millis), lat, lon, alt, rel=rel, yaw=yaw),
        )
    _require_rows(rows, source)
    return metadata, rows


def _read_dji_csv(text: str, source: Path) -> Parsed:
    metadata, records = _csv_records(text, source)
    _defaults(metadata, "dji-csv", "dji", "DJI flight CSV")
    rows: list[tuple[int, Row]] = []
    seen: set[str] = set()
    for lineno, record in records:
        where = f"{source}:{lineno}"
        lat = _num(_first(record, *_LAT), "latitude", where)
        lon = _num(_first(record, *_LON), "longitude", where)
        if lat == 0.0 and lon == 0.0:
            continue
        moment = _dji_time(_first(record, *_TIME), where)
        rel = _scaled(record, _REL_M, _REL_FT, where)
        alt = _scaled(record, _ABS_M, _ABS_FT, where)
        if alt is None:
            alt = rel if rel is not None else 0.0
        gimbal_yaw = _optional_pick(record, _GIMBAL_YAW, where)
        gimbal_pitch = _optional_pick(record, _GIMBAL_PITCH, where)
        if gimbal_pitch is not None:
            gimbal_pitch = gimbal_pitch + 90.0
        _push(
            rows,
            seen,
            lineno,
            _point(
                moment,
                lat,
                lon,
                alt,
                rel=rel,
                roll=_optional_pick(record, _ROLL, where),
                pitch=_optional_pick(record, _PITCH, where),
                yaw=_optional_pick(record, _YAW, where),
                gimbal_roll=_optional_pick(record, _GIMBAL_ROLL, where),
                gimbal_pitch=gimbal_pitch,
                gimbal_yaw=gimbal_yaw,
            ),
        )
    _require_rows(rows, source)
    return metadata, rows




def _csv_records(text: str, source: Path) -> tuple[dict[str, str], list[tuple[int, Record]]]:
    metadata = _comments(text)
    delimiter = _delimiter(text)
    kept = _data_lines(text)
    if len(kept) < 2:
        raise DroplogError(f"{source}: CSV has no samples")
    _, header_raw = kept[0]
    header_cells = next(csv.reader([header_raw], delimiter=delimiter))
    records: list[tuple[int, Record]] = []
    for lineno, raw in kept[1:]:
        values = next(csv.reader([raw], delimiter=delimiter))
        record: Record = {}
        for name, value in zip(header_cells, values, strict=False):
            for alias in _aliases(name):
                record.setdefault(alias, value.strip())
        if any(record.values()):
            records.append((lineno, record))
    return metadata, records


def _data_lines(text: str) -> list[tuple[int, str]]:
    kept: list[tuple[int, str]] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        kept.append((lineno, raw))
    return kept


def _csv_header(text: str) -> tuple[list[str], set[str], list[str]] | None:
    kept = _data_lines(text)
    if not kept:
        return None
    header_raw = kept[0][1].lstrip()
    if header_raw[:1] in "{[<":
        return None
    delimiter = _delimiter(header_raw)
    header_cells = next(csv.reader([header_raw], delimiter=delimiter))
    primary = [_flat(cell) for cell in header_cells]
    aliases = {alias for cell in header_cells for alias in _aliases(cell)}
    first: list[str] = []
    if len(kept) > 1:
        first = [cell.strip() for cell in next(csv.reader([kept[1][1]], delimiter=delimiter))]
    return primary, aliases, first




def _gps_to_utc(week: int, milliseconds: int) -> datetime:
    gps_clock = _GPS_EPOCH + timedelta(milliseconds=week * 604_800_000 + milliseconds)
    leap = 0
    for start, offset in _LEAP_SECONDS:
        if gps_clock >= start + timedelta(seconds=offset):
            leap = offset
            continue
        break
    return gps_clock - timedelta(seconds=leap)




def _dji_time(value: str, where: str) -> datetime:
    if _is_number(value):
        return _unix_utc(float(value), where)
    return parse_timestamp(value, where=where)


def _radians_column(value: float) -> float:
    if abs(value) <= 2.0 * math.pi + 0.01:
        return math.degrees(value)
    return value


def _scaled(record: Record, meters: tuple[str, ...], feet: tuple[str, ...], where: str) -> float | None:
    metric = _optional_pick(record, meters, where)
    if metric is not None:
        return metric
    imperial = _optional_pick(record, feet, where)
    if imperial is None:
        return None
    return imperial * _FOOT_M


def _optional_pick(record: Record, names: tuple[str, ...], where: str) -> float | None:
    for name in names:
        raw = record.get(name, "").strip()
        if raw:
            return _num(raw, name, where)
    return None


def _optional_num(record: Record, name: str, label: str, where: str) -> float | None:
    raw = record.get(name, "").strip()
    if not raw:
        return None
    return _num(raw, label, where)




def _first(record: Record, *names: str) -> str:
    for name in names:
        raw = record.get(name, "").strip()
        if raw:
            return raw
    return ""


def _skipped_fix(record: Record, *, minimum: int) -> bool:
    raw = record.get("fixtype", record.get("status", "")).strip()
    if not raw:
        return False
    try:
        return int(float(raw)) < minimum
    except ValueError:
        return False




def _cell(header: list[str], first: list[str], name: str) -> str:
    index = header.index(name)
    if index >= len(first):
        return ""
    return first[index]


def _is_number(value: str) -> bool:
    text = value.strip()
    if not text or text.lower() in {"nan", "inf", "+inf", "-inf"}:
        return False
    try:
        float(text)
    except ValueError:
        return False
    return True


def _has_time_utc(text: str) -> bool:
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped.startswith("#") or ":" not in stripped:
            continue
        key = stripped[1:].split(":", 1)[0].strip().lower().replace(" ", "_")
        if key == "time_utc":
            return True
    return False


def _looks_like_gpx(text: str) -> bool:
    head = text.lstrip("\ufeff").lstrip().lower()
    return head.startswith("<?xml") or head.startswith("<gpx")


def _looks_like_srt(text: str) -> bool:
    lowered = text.lower()
    return "-->" in text and ("[latitude:" in lowered or "gps(" in lowered)


def _looks_like_geojson(text: str) -> bool:
    head = text.lstrip()[:500]
    if '"coordinates"' not in text[:4000]:
        return False
    return any(marker in head for marker in ('"FeatureCollection"', '"Feature"', '"LineString"', '"MultiPoint"'))


def _delimiter(text: str) -> str:
    line = ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped and not stripped.startswith("#"):
            line = stripped
            break
    if line.count(";") > line.count(","):
        return ";"
    return ","


def _flat(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.strip().lower())


def _aliases(name: str) -> tuple[str, ...]:
    flat = _flat(name)
    if not flat:
        return ()
    if "." not in name:
        return (flat,)
    short = _flat(name.rsplit(".", 1)[-1])
    if short and short != flat:
        return (flat, short)
    return (flat,)


