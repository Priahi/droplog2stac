"""Timestamp parsing and formatting.

Drop logs and photo sidecars carry UTC timestamps. A value with no zone is
read as UTC. Output timestamps are UTC with millisecond precision.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from droplog2stac.errors import DroplogError

_RFC3339 = re.compile(
    r"^(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})[T ]"
    r"(?P<h>\d{2}):(?P<min>\d{2}):(?P<s>\d{2})"
    r"(?P<frac>\.\d+)?"
    r"(?P<tz>Z|[+-]\d{2}:\d{2})?$"
)
_EXIF_DT = re.compile(
    r"^(?P<y>\d{4}):(?P<m>\d{2}):(?P<d>\d{2})[ T]"
    r"(?P<h>\d{2}):(?P<min>\d{2}):(?P<s>\d{2})$"
)


def parse_timestamp(value: str, *, where: str) -> datetime:
    """Parse an ISO-8601 / RFC 3339 timestamp and return an aware UTC datetime."""
    text = value.strip()
    match = _RFC3339.fullmatch(text)
    if match is None:
        raise DroplogError(f"{where}: timestamp {value!r} is not ISO-8601")
    return _from_parts(match, where, zoned=True)


def parse_exif_datetime(value: str, *, where: str) -> datetime:
    """Parse an EXIF DateTimeOriginal value as UTC."""
    text = value.strip().strip("\x00")
    match = _EXIF_DT.fullmatch(text)
    if match is None:
        raise DroplogError(
            f"{where}: EXIF datetime {value!r} is not YYYY:MM:DD HH:MM:SS"
        )
    return _from_parts(match, where, zoned=False)


def format_timestamp(moment: datetime) -> str:
    """Format a datetime as UTC RFC 3339 with milliseconds."""
    if moment.tzinfo is None:
        aware = moment.replace(tzinfo=timezone.utc)
    else:
        aware = moment.astimezone(timezone.utc)
    millis = aware.microsecond // 1000
    return aware.strftime("%Y-%m-%dT%H:%M:%S.") + f"{millis:03d}Z"


def _from_parts(match: re.Match[str], where: str, *, zoned: bool) -> datetime:
    try:
        wall = datetime(
            int(match.group("y")),
            int(match.group("m")),
            int(match.group("d")),
            int(match.group("h")),
            int(match.group("min")),
            int(match.group("s")),
        )
    except ValueError as exc:
        raise DroplogError(f"{where}: timestamp is not a real calendar time") from exc
    fraction = match.groupdict().get("frac")
    micros = 0
    if fraction:
        digits = fraction[1:]
        micros = int(digits[:6].ljust(6, "0"))
    wall = wall.replace(microsecond=micros)
    if not zoned:
        return wall.replace(tzinfo=timezone.utc)
    tz_text = match.group("tz")
    if tz_text is None or tz_text == "Z":
        return wall.replace(tzinfo=timezone.utc)
    sign = 1 if tz_text[0] == "+" else -1
    hours = int(tz_text[1:3])
    minutes = int(tz_text[4:6])
    if hours > 23 or minutes > 59:
        raise DroplogError(f"{where}: timestamp offset {tz_text} is out of range")
    offset = timedelta(seconds=sign * (hours * 3600 + minutes * 60))
    local = wall.replace(tzinfo=timezone(offset))
    return local.astimezone(timezone.utc)
