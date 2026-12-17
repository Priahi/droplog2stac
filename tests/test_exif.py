"""JPEG EXIF, XMP, and sidecar discovery."""

from datetime import datetime, timedelta, timezone

import pytest

from droplog2stac.exif_meta import read_jpeg_tags
from droplog2stac.photos import discover_images
from tests.jpeg_bytes import make_exif_jpeg, make_xmp_jpeg

WHEN = datetime(2024, 6, 15, 18, 0, tzinfo=timezone.utc)


def test_exif_roundtrip_gps_and_time(tmp_path):
    path = tmp_path / "IMG_0001.JPG"
    path.write_bytes(make_exif_jpeg(when=WHEN, lat=37.5, lon=-122.25, alt=120.5))
    tags = read_jpeg_tags(path)
    assert tags.timestamp == WHEN
    assert tags.lat == pytest.approx(37.5, abs=1e-4)
    assert tags.lon == pytest.approx(-122.25, abs=1e-4)
    assert tags.alt_m == pytest.approx(120.5, abs=1e-4)


def test_xmp_only_and_empty_jpeg(tmp_path):
    xmp = tmp_path / "XMP.JPG"
    xmp.write_bytes(make_xmp_jpeg(when=WHEN, lat=10.0, lon=20.0, alt=30.0))
    tags = read_jpeg_tags(xmp)
    assert tags.timestamp == WHEN
    assert tags.lat == pytest.approx(10, abs=1e-4)
    assert tags.lon == pytest.approx(20, abs=1e-4)
    empty = tmp_path / "EMPTY.JPG"
    empty.write_bytes(b"\xff\xd8\xff\xd9")
    assert read_jpeg_tags(empty).timestamp is None
    note = tmp_path / "note.txt"
    note.write_text("hello", encoding="utf-8")
    assert read_jpeg_tags(note).lat is None


def test_sidecar_overrides_exif(tmp_path):
    image = tmp_path / "IMG_0001.JPG"
    image.write_bytes(make_exif_jpeg(when=WHEN, lat=37.5, lon=-122.25, alt=120.5))
    sidecar = tmp_path / "IMG_0001.JPG.json"
    sidecar.write_text(
        '{"timestamp": "2024-06-15T18:00:05Z", "lat": 38.0}\n',
        encoding="utf-8",
    )
    found = discover_images(tmp_path)
    assert len(found) == 1
    assert found[0].filename == "IMG_0001.JPG"
    assert found[0].timestamp == WHEN + timedelta(seconds=5)
    assert found[0].lat == pytest.approx(38, abs=1e-4)
    assert found[0].lon == pytest.approx(-122.25, abs=1e-4)
    assert found[0].path == image
