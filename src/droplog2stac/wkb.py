"""Well-known binary (WKB) for Point and Polygon geometries.

The encoding is the OGC WKB used by GeoParquet: little-endian, XY only,
longitude then latitude. ISO WKB type flags are accepted on read.
"""

from __future__ import annotations

import struct
from collections.abc import Sequence

from droplog2stac.errors import DroplogError


def point_wkb(lon: float, lat: float) -> bytes:
    return struct.pack("<BIdd", 1, 1, float(lon), float(lat))


def polygon_wkb(ring: Sequence[tuple[float, float] | Sequence[float]]) -> bytes:
    points = [(float(lon), float(lat)) for lon, lat in ring]
    if len(points) < 4:
        raise DroplogError("a polygon ring needs at least four positions")
    if points[0] != points[-1]:
        points.append(points[0])
    header = struct.pack("<BII", 1, 3, 1)
    body = struct.pack("<I", len(points))
    coords = b"".join(struct.pack("<dd", lon, lat) for lon, lat in points)
    return header + body + coords


def geometry_wkb(geometry: dict) -> bytes:
    kind = geometry.get("type")
    if kind == "Point":
        lon, lat = geometry["coordinates"]
        return point_wkb(lon, lat)
    if kind == "Polygon":
        return polygon_wkb(geometry["coordinates"][0])
    raise DroplogError(f"unsupported GeoJSON geometry type {kind!r}")


def decode_wkb(data: bytes) -> dict:
    """Decode a Point or Polygon WKB blob into a GeoJSON geometry dict."""
    if len(data) < 5:
        raise DroplogError("WKB is too short")
    order = data[0]
    if order == 1:
        endian = "<"
    elif order == 0:
        endian = ">"
    else:
        raise DroplogError("WKB byte order is not 0 or 1")
    raw_type = struct.unpack_from(endian + "I", data, 1)[0]
    has_srid = bool(raw_type & 0x20000000)
    base = raw_type & 0xFF
    offset = 9 if has_srid else 5
    if base == 1:
        lon, lat = struct.unpack_from(endian + "dd", data, offset)
        return {"type": "Point", "coordinates": [lon, lat]}
    if base == 3:
        ring_count = struct.unpack_from(endian + "I", data, offset)[0]
        offset += 4
        rings: list[list[list[float]]] = []
        for _ in range(ring_count):
            if offset + 4 > len(data):
                raise DroplogError("WKB polygon is truncated")
            count = struct.unpack_from(endian + "I", data, offset)[0]
            offset += 4
            ring: list[list[float]] = []
            for _ in range(count):
                if offset + 16 > len(data):
                    raise DroplogError("WKB polygon is truncated")
                lon, lat = struct.unpack_from(endian + "dd", data, offset)
                offset += 16
                ring.append([lon, lat])
            rings.append(ring)
        return {"type": "Polygon", "coordinates": rings}
    raise DroplogError(f"unsupported WKB type {raw_type}")
