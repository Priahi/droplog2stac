"""Minimal JPEG EXIF and XMP reader.

The reader pulls DateTimeOriginal (EXIF tag 0x9003), GPS latitude, longitude,
and altitude from the TIFF IFDs inside an APP1 segment, plus the same fields
when a second APP1 segment carries an XMP packet. Decimal XMP GPS values are
read. EXIF fills any field XMP left empty, and EXIF wins when both are present.
Files that are not JPEGs, and JPEGs with no metadata, yield empty tags.
"""

from __future__ import annotations

import re
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from droplog2stac.errors import DroplogError
from droplog2stac.timeutil import parse_exif_datetime, parse_timestamp

_XMP_MARK = b"http://ns.adobe.com/xap/1.0/\x00"
_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}
_READ_LIMIT = 2_000_000


@dataclass(frozen=True)
class JpegTags:
    """Metadata found inside one JPEG. Missing fields stay ``None``."""

    timestamp: datetime | None = None
    lat: float | None = None
    lon: float | None = None
    alt_m: float | None = None


def read_jpeg_tags(path: Path) -> JpegTags:
    """Read EXIF and XMP capture tags from a JPEG file."""
    try:
        blob = path.read_bytes()[:_READ_LIMIT]
    except OSError as exc:
        raise DroplogError(f"could not read {path}: {exc.strerror}") from exc
    if len(blob) < 4 or blob[0:2] != b"\xff\xd8":
        return JpegTags()
    xmp = JpegTags()
    exif = JpegTags()
    for marker, payload in _app1_segments(blob):
        del marker
        if payload.startswith(b"Exif\x00\x00"):
            exif = _parse_exif(payload[6:], path)
        elif payload.startswith(_XMP_MARK):
            xml = payload[len(_XMP_MARK) :].decode("utf-8", errors="replace")
            xmp = _parse_xmp(xml, path)
    return JpegTags(
        timestamp=exif.timestamp if exif.timestamp is not None else xmp.timestamp,
        lat=exif.lat if exif.lat is not None else xmp.lat,
        lon=exif.lon if exif.lon is not None else xmp.lon,
        alt_m=exif.alt_m if exif.alt_m is not None else xmp.alt_m,
    )


def _app1_segments(blob: bytes) -> Iterator[tuple[int, bytes]]:
    index = 2
    limit = len(blob)
    while index + 1 < limit:
        if blob[index] != 0xFF:
            return
        while index < limit and blob[index] == 0xFF:
            index += 1
        if index >= limit:
            return
        marker = blob[index]
        index += 1
        if marker in {0xD9, 0xDA}:
            return
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        if index + 2 > limit:
            return
        length = struct.unpack_from(">H", blob, index)[0]
        if length < 2 or index + length > limit:
            return
        payload = blob[index + 2 : index + length]
        if marker == 0xE1:
            yield marker, payload
        index += length


def _parse_exif(tiff: bytes, path: Path) -> JpegTags:
    if len(tiff) < 8:
        raise DroplogError(f"{path}: EXIF TIFF header is truncated")
    if tiff[0:2] == b"II":
        endian = "<"
    elif tiff[0:2] == b"MM":
        endian = ">"
    else:
        raise DroplogError(f"{path}: EXIF byte order is not II or MM")
    magic = struct.unpack_from(endian + "H", tiff, 2)[0]
    if magic != 42:
        raise DroplogError(f"{path}: EXIF TIFF magic is {magic}, expected 42")
    offset = struct.unpack_from(endian + "I", tiff, 4)[0]
    ifd0 = _read_ifd(tiff, offset, endian, path)
    exif_ifd = _child_ifd(tiff, ifd0, 0x8769, endian, path)
    gps_ifd = _child_ifd(tiff, ifd0, 0x8825, endian, path)
    timestamp = None
    if exif_ifd and 0x9003 in exif_ifd:
        raw = _entry_text(tiff, exif_ifd[0x9003], endian)
        timestamp = parse_exif_datetime(raw, where=str(path))
    lat = lon = alt = None
    if gps_ifd:
        lat = _gps_axis(tiff, gps_ifd, ref_tag=1, value_tag=2, negative="S", endian=endian)
        lon = _gps_axis(tiff, gps_ifd, ref_tag=3, value_tag=4, negative="W", endian=endian)
        if 6 in gps_ifd:
            values = _rationals(tiff, gps_ifd[6], endian)
            if values:
                alt = values[0]
                ref = _entry_bytes(tiff, gps_ifd.get(5), endian) if 5 in gps_ifd else b""
                if ref[:1] == b"\x01":
                    alt = -alt
    return JpegTags(timestamp=timestamp, lat=lat, lon=lon, alt_m=alt)


def _child_ifd(tiff: bytes, parent: dict, tag: int, endian: str, path: Path) -> dict | None:
    if tag not in parent:
        return None
    offset = struct.unpack(endian + "I", parent[tag][2])[0]
    return _read_ifd(tiff, offset, endian, path)


def _read_ifd(tiff: bytes, offset: int, endian: str, path: Path) -> dict:
    if offset < 0 or offset + 2 > len(tiff):
        raise DroplogError(f"{path}: EXIF IFD offset {offset} is outside the header")
    count = struct.unpack_from(endian + "H", tiff, offset)[0]
    entries: dict[int, tuple[int, int, bytes]] = {}
    cursor = offset + 2
    for _ in range(count):
        if cursor + 12 > len(tiff):
            raise DroplogError(f"{path}: EXIF IFD is truncated")
        tag, typ, number, raw = struct.unpack_from(endian + "HHI4s", tiff, cursor)
        entries[tag] = (typ, number, raw)
        cursor += 12
    return entries


def _entry_blob(tiff: bytes, entry: tuple[int, int, bytes], endian: str) -> bytes:
    typ, count, raw = entry
    size = _TYPE_SIZE.get(typ)
    if size is None:
        return b""
    nbytes = size * count
    if nbytes <= 4:
        return raw[:nbytes]
    offset = struct.unpack(endian + "I", raw)[0]
    if offset < 0 or offset + nbytes > len(tiff):
        return b""
    return tiff[offset : offset + nbytes]


def _entry_text(tiff: bytes, entry: tuple[int, int, bytes], endian: str) -> str:
    return _entry_blob(tiff, entry, endian).split(b"\x00", 1)[0].decode("ascii", errors="replace")


def _entry_bytes(tiff: bytes, entry: tuple[int, int, bytes] | None, endian: str) -> bytes:
    if entry is None:
        return b""
    return _entry_blob(tiff, entry, endian)


def _rationals(tiff: bytes, entry: tuple[int, int, bytes], endian: str) -> list[float]:
    blob = _entry_blob(tiff, entry, endian)
    values: list[float] = []
    for index in range(0, len(blob) - 7, 8):
        numerator, denominator = struct.unpack_from(endian + "II", blob, index)
        values.append(numerator / denominator if denominator else 0.0)
    return values


def _gps_axis(
    tiff: bytes,
    gps_ifd: dict,
    *,
    ref_tag: int,
    value_tag: int,
    negative: str,
    endian: str,
) -> float | None:
    if value_tag not in gps_ifd:
        return None
    parts = _rationals(tiff, gps_ifd[value_tag], endian)
    if len(parts) < 3:
        return None
    decimal = parts[0] + parts[1] / 60.0 + parts[2] / 3600.0
    ref = _entry_text(tiff, gps_ifd[ref_tag], endian).upper() if ref_tag in gps_ifd else ""
    if ref.startswith(negative):
        decimal = -decimal
    return decimal


def _parse_xmp(xml: str, path: Path) -> JpegTags:
    timestamp = None
    for local in ("DateTimeOriginal", "CreateDate"):
        found = _xmp_attr(xml, local)
        if found:
            timestamp = parse_timestamp(found, where=f"{path} XMP {local}")
            break
    lat = _decimal_attr(xml, "GPSLatitude")
    lon = _decimal_attr(xml, "GPSLongitude")
    alt = _decimal_attr(xml, "GPSAltitude")
    return JpegTags(timestamp=timestamp, lat=lat, lon=lon, alt_m=alt)


def _xmp_attr(xml: str, local: str) -> str | None:
    match = re.search(rf'(?:[\w.-]+:)?{re.escape(local)}\s*=\s*"([^"]*)"', xml)
    if match is None:
        return None
    text = match.group(1).strip()
    return text or None


def _decimal_attr(xml: str, local: str) -> float | None:
    text = _xmp_attr(xml, local)
    if text is None or not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text):
        return None
    return float(text)
