"""Build tiny JPEGs with EXIF or XMP so metadata tests stay offline."""

import struct
from datetime import datetime, timezone


def make_exif_jpeg(*, when: datetime, lat: float, lon: float, alt: float) -> bytes:
    stamp = when.astimezone(timezone.utc).strftime("%Y:%m:%d %H:%M:%S")
    payload = b"Exif\x00\x00" + _tiff(stamp, lat, lon, alt)
    return _jpeg(payload)


def make_xmp_jpeg(*, when: datetime, lat: float, lon: float, alt: float) -> bytes:
    stamp = when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    xml = (
        '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:exif="http://ns.adobe.com/exif/1.0/"'
        f' exif:DateTimeOriginal="{stamp}" exif:GPSLatitude="{lat}"'
        f' exif:GPSLongitude="{lon}" exif:GPSAltitude="{alt}"/>'
        "</rdf:RDF></x:xmpmeta><?xpacket end='w'?>"
    )
    payload = b"http://ns.adobe.com/xap/1.0/\x00" + xml.encode("utf-8")
    return _jpeg(payload)


def _jpeg(payload: bytes) -> bytes:
    segment = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    return b"\xff\xd8" + segment + b"\xff\xd9"


def _tiff(stamp: str, lat: float, lon: float, alt: float) -> bytes:
    dt_bytes = stamp.encode("ascii") + b"\x00"
    if len(dt_bytes) != 20:
        raise ValueError("EXIF datetime must be 19 characters")
    lat_ref = b"N\x00" if lat >= 0 else b"S\x00"
    lon_ref = b"E\x00" if lon >= 0 else b"W\x00"
    lat_bytes = _dms(abs(lat))
    lon_bytes = _dms(abs(lon))
    alt_bytes = struct.pack("<II", int(round(abs(alt) * 1000)), 1000)
    alt_ref = 0 if alt >= 0 else 1

    ifd0_size = 2 + 2 * 12 + 4
    exif_size = 2 + 12 + 4
    gps_size = 2 + 6 * 12 + 4
    ifd0_off = 8
    exif_off = ifd0_off + ifd0_size
    gps_off = exif_off + exif_size
    pool = gps_off + gps_size
    dt_off = pool
    lat_off = dt_off + len(dt_bytes)
    lon_off = lat_off + len(lat_bytes)
    alt_off = lon_off + len(lon_bytes)

    def entry(tag: int, typ: int, count: int, value: int) -> bytes:
        return struct.pack("<HHII", tag, typ, count, value)

    def inline_ascii(blob: bytes) -> int:
        return struct.unpack("<I", blob.ljust(4, b"\x00"))[0]

    gps_entries = [
        entry(1, 2, 2, inline_ascii(lat_ref)),
        entry(2, 5, 3, lat_off),
        entry(3, 2, 2, inline_ascii(lon_ref)),
        entry(4, 5, 3, lon_off),
        entry(5, 1, 1, alt_ref),
        entry(6, 5, 1, alt_off),
    ]
    exif_entries = [entry(0x9003, 2, 20, dt_off)]
    ifd0_entries = [entry(0x8769, 4, 1, exif_off), entry(0x8825, 4, 1, gps_off)]

    buf = bytearray(b"II\x2a\x00" + struct.pack("<I", ifd0_off))
    buf += struct.pack("<H", len(ifd0_entries))
    for item in ifd0_entries:
        buf += item
    buf += struct.pack("<I", 0)
    buf += struct.pack("<H", len(exif_entries))
    for item in exif_entries:
        buf += item
    buf += struct.pack("<I", 0)
    buf += struct.pack("<H", len(gps_entries))
    for item in gps_entries:
        buf += item
    buf += struct.pack("<I", 0)
    if len(buf) != pool:
        raise ValueError(f"TIFF layout drifted: {len(buf)} != {pool}")
    buf += dt_bytes + lat_bytes + lon_bytes + alt_bytes
    return bytes(buf)


def _dms(value: float) -> bytes:
    degrees = int(value)
    minutes_f = (value - degrees) * 60.0
    minutes = int(minutes_f)
    seconds = (minutes_f - minutes) * 60.0
    second_num = int(round(seconds * 10000))
    parts = ((degrees, 1), (minutes, 1), (second_num, 10000))
    return b"".join(struct.pack("<II", num, den) for num, den in parts)
