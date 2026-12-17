"""Drop-log, edge-telemetry, and flight-track parsers.

Drop logs use one column vocabulary in three text forms:

* CSV, ``.dlog``, or ``.txt`` with a header row and ``#`` metadata comments
* JSON Lines (``.jsonl``, ``.ndjson``), one object per line
* A JSON array, or an object with a ``samples`` array

A line or object ``{"type": "header", ...}`` sets metadata and is not a sample.
PX4, ArduPilot, DJI, GPX, and GeoJSON tracks are read by ``tracks`` and then
normalized into the same samples.
"""

from __future__ import annotations

import csv
import io
import json
import math
from pathlib import Path

from droplog2stac.errors import DroplogError
from droplog2stac.models import FlightLog, TelemetrySample
from droplog2stac.timeutil import parse_timestamp
from droplog2stac.tracks import apply_track_captures, detect_track_format, read_track

_ALIASES: dict[str, tuple[str, ...]] = {
    "timestamp": ("timestamp", "timestamp_utc", "time", "datetime", "utc"),
    "lat": ("lat", "latitude", "lat_deg"),
    "lon": ("lon", "lng", "longitude", "lon_deg"),
    "alt_m": ("alt_m", "altitude_m", "alt", "altitude"),
    "rel_alt_m": ("rel_alt_m", "agl_m", "relative_alt_m", "rel_alt"),
    "roll_deg": ("roll_deg", "roll"),
    "pitch_deg": ("pitch_deg", "pitch"),
    "yaw_deg": ("yaw_deg", "yaw", "heading", "heading_deg"),
    "photo": ("photo", "image", "filename", "file"),
    "capture": ("capture", "trigger", "shutter"),
    "gimbal_roll_deg": ("gimbal_roll_deg", "gimbal_roll"),
    "gimbal_pitch_deg": ("gimbal_pitch_deg", "gimbal_pitch"),
    "gimbal_yaw_deg": ("gimbal_yaw_deg", "gimbal_yaw"),
}

_TRUE = {"1", "true", "yes", "y", "t"}
_FALSE = {"0", "false", "no", "n", "f"}


def parse_log(path: Path | str) -> FlightLog:
    """Read a flight log from disk."""
    source = Path(path)
    if not source.is_file():
        raise DroplogError(f"log not found: {source}")
    try:
        text = source.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise DroplogError(f"could not read log {source}: {exc.strerror}") from exc
    except UnicodeDecodeError as exc:
        raise DroplogError(f"could not read log {source}: not valid UTF-8") from exc
    if not text.strip():
        raise DroplogError(f"{source}: log is empty")
    track_kind = detect_track_format(source, text)
    if track_kind is None:
        metadata, rows = _read_drop_log(source, text)
        metadata.setdefault("source_format", "drop-log")
        samples = _samples_from_rows(rows, source)
    else:
        metadata, rows = read_track(track_kind, text, source)
        samples = apply_track_captures(_samples_from_rows(rows, source))
    return FlightLog(samples=tuple(samples), metadata=metadata, source=source.name)


def _read_drop_log(source: Path, text: str) -> tuple[dict[str, str], list[tuple[int, dict[str, object]]]]:
    kind = _detect_format(source, text)
    if kind == "json":
        return _parse_json_document(text, source)
    if kind == "jsonl":
        return _parse_jsonl(text, source)
    if kind == "csv":
        return _parse_csv(text, source)
    raise DroplogError(f"{source}: unsupported log format {kind!r}")


def _detect_format(path: Path, text: str) -> str:
    suffix = path.suffix.lower()
    if suffix in {".jsonl", ".ndjson"}:
        return "jsonl"
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if suffix == ".json":
        return "jsonl" if len(lines) > 1 and all(line.lstrip().startswith("{") for line in lines) else "json"
    if lines and (lines[0].lstrip().startswith("{") or lines[0].lstrip().startswith("[")):
        if len(lines) > 1 and all(line.lstrip().startswith("{") for line in lines):
            return "jsonl"
        return "json"
    return "csv"


def _parse_csv(text: str, source: Path) -> tuple[dict[str, str], list[tuple[int, dict]]]:
    metadata: dict[str, str] = {}
    kept: list[str] = []
    for _lineno, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            _consume_comment(stripped[1:].strip(), metadata)
            continue
        kept.append(raw)
    if not kept:
        raise DroplogError(f"{source}: log has no header or samples")
    reader = csv.DictReader(io.StringIO("\n".join(kept)))
    if reader.fieldnames is None:
        raise DroplogError(f"{source}: log has no header row")
    rows: list[tuple[int, dict]] = []
    # The header is the first kept line. Data lines follow in order.
    data_line_offset = 1
    for index, row in enumerate(reader, start=1):
        rows.append((index + data_line_offset, dict(row)))
    if not rows:
        raise DroplogError(f"{source}: log has a header but no samples")
    return metadata, rows


def _consume_comment(body: str, metadata: dict[str, str]) -> None:
    if not body:
        return
    if ":" in body:
        key, value = body.split(":", 1)
        key = key.strip().lower().replace(" ", "_")
        if key:
            metadata[key] = value.strip()
        return
    parts = body.split()
    if len(parts) == 2 and parts[0].lower() == "droplog":
        metadata["droplog"] = parts[1]


def _parse_jsonl(text: str, source: Path) -> tuple[dict[str, str], list[tuple[int, dict]]]:
    metadata: dict[str, str] = {}
    rows: list[tuple[int, dict]] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            if stripped.startswith("#"):
                _consume_comment(stripped[1:].strip(), metadata)
            continue
        try:
            value = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise DroplogError(f"{source}:{lineno}: invalid JSON ({exc.msg})") from exc
        if not isinstance(value, dict):
            raise DroplogError(f"{source}:{lineno}: each JSONL record must be an object")
        if _is_header(value):
            _consume_header(value, metadata)
            continue
        rows.append((lineno, value))
    if not rows:
        raise DroplogError(f"{source}: log has no samples")
    return metadata, rows


def _parse_json_document(text: str, source: Path) -> tuple[dict[str, str], list[tuple[int, dict]]]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DroplogError(f"{source}: invalid JSON ({exc.msg})") from exc
    metadata: dict[str, str] = {}
    if isinstance(value, list):
        records = value
    elif isinstance(value, dict) and isinstance(value.get("samples"), list):
        records = value["samples"]
        for key, item in value.items():
            if key == "samples" or item is None:
                continue
            metadata[str(key).lower()] = item if isinstance(item, str) else json.dumps(item)
    elif isinstance(value, dict):
        records = [value]
    else:
        raise DroplogError(f"{source}: JSON log must be an object or an array")
    rows: list[tuple[int, dict]] = []
    for index, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            raise DroplogError(f"{source}: sample {index} is not an object")
        if _is_header(record):
            _consume_header(record, metadata)
            continue
        rows.append((index, record))
    if not rows:
        raise DroplogError(f"{source}: log has no samples")
    return metadata, rows


def _is_header(value: dict) -> bool:
    marker = value.get("type", value.get("_header"))
    if isinstance(marker, str) and marker.lower() == "header":
        return True
    return marker is True


def _consume_header(value: dict, metadata: dict[str, str]) -> None:
    for key, item in value.items():
        if key in {"type", "_header"} or item is None:
            continue
        metadata[str(key).lower()] = item if isinstance(item, str) else json.dumps(item)


def _samples_from_rows(rows: list[tuple[int, dict]], source: Path) -> list[TelemetrySample]:
    samples: list[TelemetrySample] = []
    for lineno, row in rows:
        where = f"{source}:{lineno}"
        samples.append(_sample_from_mapping(row, where))
    samples.sort(key=lambda sample: sample.timestamp)
    for previous, current in zip(samples, samples[1:], strict=False):
        if previous.timestamp == current.timestamp:
            stamp = previous.timestamp.isoformat()
            raise DroplogError(f"{source}: duplicate timestamp {stamp}")
    return samples


def _sample_from_mapping(row: dict, where: str) -> TelemetrySample:
    lowered = {
        str(key).strip().lower(): value
        for key, value in row.items()
        if key is not None and str(key).strip()
    }
    timestamp = _require(lowered, "timestamp", where)
    if not isinstance(timestamp, str):
        timestamp = str(timestamp)
    moment = parse_timestamp(timestamp, where=where)
    lat = _as_float(_require(lowered, "lat", where), "lat", where)
    lon = _as_float(_require(lowered, "lon", where), "lon", where)
    alt = _as_float(_require(lowered, "alt_m", where), "alt_m", where)
    if not -90.0 <= lat <= 90.0:
        raise DroplogError(f"{where}: lat {lat} is outside -90..90")
    if not -180.0 <= lon <= 180.0:
        raise DroplogError(f"{where}: lon {lon} is outside -180..180")
    rel = _optional_float(lowered, "rel_alt_m", where)
    roll = _zero_float(lowered, "roll_deg", where)
    pitch = _zero_float(lowered, "pitch_deg", where)
    yaw = _zero_float(lowered, "yaw_deg", where)
    photo = _optional_str(lowered, "photo")
    capture = _optional_bool(lowered, "capture", where)
    return TelemetrySample(
        timestamp=moment,
        lat=lat,
        lon=lon,
        alt_m=alt,
        rel_alt_m=rel,
        roll_deg=roll,
        pitch_deg=pitch,
        yaw_deg=yaw,
        photo=photo,
        capture=capture or bool(photo),
        gimbal_roll_deg=_optional_float(lowered, "gimbal_roll_deg", where),
        gimbal_pitch_deg=_optional_float(lowered, "gimbal_pitch_deg", where),
        gimbal_yaw_deg=_optional_float(lowered, "gimbal_yaw_deg", where),
    )


def _require(row: dict, canonical: str, where: str) -> object:
    value = _lookup(row, canonical)
    if value is None or value == "":
        names = ", ".join(_ALIASES[canonical])
        raise DroplogError(f"{where}: missing {canonical} (accepted columns: {names})")
    return value


def _lookup(row: dict, canonical: str) -> object | None:
    for name in _ALIASES[canonical]:
        if name in row and row[name] not in (None, ""):
            return row[name]
    return None


def _zero_float(row: dict, canonical: str, where: str) -> float:
    value = _optional_float(row, canonical, where)
    if value is None:
        return 0.0
    return value


def _optional_float(row: dict, canonical: str, where: str) -> float | None:
    value = _lookup(row, canonical)
    if value is None:
        return None
    return _as_float(value, canonical, where)


def _optional_str(row: dict, canonical: str) -> str | None:
    value = _lookup(row, canonical)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_bool(row: dict, canonical: str, where: str) -> bool:
    value = _lookup(row, canonical)
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value in (0, 1):
            return bool(value)
        raise DroplogError(f"{where}: {canonical} must be true or false")
    text = str(value).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise DroplogError(f"{where}: {canonical} must be true or false")


def _as_float(value: object, name: str, where: str) -> float:
    if isinstance(value, bool) or value is None:
        raise DroplogError(f"{where}: {name} is not a number")
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        try:
            number = float(str(value).strip())
        except ValueError as exc:
            raise DroplogError(f"{where}: {name} is not a number") from exc
    if not math.isfinite(number):
        raise DroplogError(f"{where}: {name} is not finite")
    return number
