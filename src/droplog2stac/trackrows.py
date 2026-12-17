"""Row builders shared by the flight-track readers."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path

from droplog2stac.errors import DroplogError

Row = dict[str, object]
Parsed = tuple[dict[str, str], list[tuple[int, Row]]]


def _comments(text: str) -> dict[str, str]:
    metadata: dict[str, str] = {}
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped.startswith("#"):
            continue
        body = stripped[1:].strip()
        if ":" not in body:
            continue
        key, value = body.split(":", 1)
        key = key.strip().lower().replace(" ", "_")
        if key:
            metadata[key] = value.strip()
    return metadata


def _defaults(metadata: dict[str, str], source_format: str, platform: str, description: str) -> None:
    metadata.setdefault("source_format", source_format)
    metadata.setdefault("platform", platform)
    metadata.setdefault("description", description)


def _point(
    moment: datetime,
    lat: float,
    lon: float,
    alt: float,
    *,
    rel: float | None = None,
    roll: float | None = None,
    pitch: float | None = None,
    yaw: float | None = None,
    gimbal_roll: float | None = None,
    gimbal_pitch: float | None = None,
    gimbal_yaw: float | None = None,
) -> Row:
    row: Row = {"timestamp": _iso(moment), "lat": lat, "lon": lon, "alt_m": alt}
    if rel is not None:
        row["rel_alt_m"] = rel
    if roll is not None:
        row["roll_deg"] = roll
    if pitch is not None:
        row["pitch_deg"] = pitch
    if yaw is not None:
        row["yaw_deg"] = yaw
    if gimbal_roll is not None:
        row["gimbal_roll_deg"] = gimbal_roll
    if gimbal_pitch is not None:
        row["gimbal_pitch_deg"] = gimbal_pitch
    if gimbal_yaw is not None:
        row["gimbal_yaw_deg"] = gimbal_yaw
    return row


def _push(rows: list[tuple[int, Row]], seen: set[str], lineno: int, row: Row) -> None:
    stamp = str(row["timestamp"])
    if stamp in seen:
        return
    seen.add(stamp)
    rows.append((lineno, row))


def _require_rows(rows: list[tuple[int, Row]], source: Path) -> None:
    if not rows:
        raise DroplogError(f"{source}: no GPS samples")

def _unix_utc(value: float, where: str) -> datetime:
    if value >= 1e14:
        seconds = value / 1_000_000.0
    elif value >= 1e12:
        seconds = value / 1_000.0
    elif value >= 1e9:
        seconds = value
    else:
        raise DroplogError(f"{where}: UTC time {value} is not seconds, milliseconds, or microseconds")
    return datetime.fromtimestamp(seconds, tz=timezone.utc)

def _num(value: object, name: str, where: str) -> float:
    if isinstance(value, bool) or value is None:
        raise DroplogError(f"{where}: {name} is not a number")
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value)
        except ValueError as exc:
            raise DroplogError(f"{where}: {name} is not a number") from exc
    else:
        raise DroplogError(f"{where}: {name} is not a number")
    if not math.isfinite(number):
        raise DroplogError(f"{where}: {name} is not finite")
    return number

def _iso(moment: datetime) -> str:
    aware = moment.astimezone(timezone.utc)
    return aware.strftime("%Y-%m-%dT%H:%M:%S.") + f"{aware.microsecond:06d}Z"
