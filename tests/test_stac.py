"""STAC item, collection, and catalog validation."""

import json
from datetime import timedelta

import pytest

from droplog2stac.catalog import build_catalog
from droplog2stac.stac import validate_collection, validate_item
from droplog2stac.timeutil import format_timestamp
from tests.conftest import T0


def _build(tmp_path, fixtures, version="1.1.0"):
    out = tmp_path / version
    return build_catalog(
        fixtures / "sample.dlog",
        out,
        camera_path=fixtures / "camera.json",
        stac_version=version,
    )


def test_versions_use_the_matching_projection_field(tmp_path, fixtures):
    current = _build(tmp_path, fixtures, "1.1.0")
    legacy = _build(tmp_path, fixtures, "1.0.0")
    current_text = current.collection_path.read_text(encoding="utf-8") + "".join(
        path.read_text(encoding="utf-8") for path in current.item_paths
    )
    legacy_text = "".join(path.read_text(encoding="utf-8") for path in legacy.item_paths)
    assert '"proj:code": "EPSG:4326"' in current_text
    assert "proj:epsg" not in current_text
    assert '"proj:epsg": 4326' in legacy_text
    assert "proj:code" not in legacy_text
    collection = json.loads(current.collection_path.read_text(encoding="utf-8"))
    assert collection["type"] == "Collection"
    assert collection["license"] == "proprietary"
    assert collection["extent"]["temporal"]["interval"][0][0] == format_timestamp(T0)
    assert len([link for link in collection["links"] if link["rel"] == "item"]) == 3


def test_items_are_closed_polygons_with_view_fields(tmp_path, fixtures):
    result = _build(tmp_path, fixtures)
    for path in result.item_paths:
        item = json.loads(path.read_text(encoding="utf-8"))
        assert validate_item(item, "1.1.0") == []
        ring = item["geometry"]["coordinates"][0]
        assert ring[0] == ring[-1]
        assert len(ring) >= 4
        assert item["properties"]["view:off_nadir"] == pytest.approx(0, abs=5)
        assert item["bbox"][0] <= item["bbox"][2]
        assert item["collection"] == "flight"
        assert item["properties"]["droplog:match"] == "filename"
        assert item["assets"]["image"]["href"]


def test_oblique_item_has_view_azimuth(tmp_path):
    log = tmp_path / "oblique.dlog"
    log.write_text(
        "timestamp,lat,lon,alt_m,rel_alt_m,roll_deg,pitch_deg,yaw_deg\n"
        "2024-06-15T18:00:00Z,0,0,100,100,0,30,0\n",
        encoding="utf-8",
    )
    camera = tmp_path / "cam.json"
    camera.write_text(
        '{"id":"square","focal_length_mm":20,"sensor_width_mm":20,'
        '"sensor_height_mm":20,"image_width_px":2000,"image_height_px":2000}\n',
        encoding="utf-8",
    )
    result = build_catalog(log, tmp_path / "out", camera_path=camera, stac_version="1.1.0")
    item = json.loads(result.item_paths[0].read_text(encoding="utf-8"))
    assert item["properties"]["view:off_nadir"] == pytest.approx(30, abs=1e-4)
    assert item["properties"]["view:azimuth"] == pytest.approx(0, abs=1e-3)
    assert item["properties"]["droplog:geometry"] == "footprint"


def test_tampered_item_and_extent_fail(tmp_path, fixtures):
    result = _build(tmp_path, fixtures)
    item = json.loads(result.item_paths[0].read_text(encoding="utf-8"))
    item["properties"]["datetime"] = "yesterday"
    assert any("datetime" in error for error in validate_item(item, "1.1.0"))
    item = json.loads(result.item_paths[0].read_text(encoding="utf-8"))
    item["bbox"] = [0, 0, 1, 1]
    assert any("bbox" in error for error in validate_item(item, "1.1.0"))
    item = json.loads(result.item_paths[0].read_text(encoding="utf-8"))
    item["assets"]["image"]["href"] = ""
    assert any("href" in error for error in validate_item(item, "1.1.0"))
    collection = json.loads(result.collection_path.read_text(encoding="utf-8"))
    items = [json.loads(path.read_text(encoding="utf-8")) for path in result.item_paths]
    collection["extent"]["spatial"]["bbox"] = [[0, 0, 0.001, 0.001]]
    assert any("spatial extent" in error for error in validate_collection(collection, items, "1.1.0"))
    collection = json.loads(result.collection_path.read_text(encoding="utf-8"))
    late = format_timestamp(T0 + timedelta(days=2))
    collection["extent"]["temporal"]["interval"] = [[late, late]]
    assert any("temporal extent" in error for error in validate_collection(collection, items, "1.1.0"))


def test_ground_elevation_header_builds_a_footprint(tmp_path):
    log = tmp_path / "agl.dlog"
    log.write_text(
        "\n".join(
            [
                "# ground_elevation_m: 30",
                "timestamp,lat,lon,alt_m",
                "2024-06-15T18:00:00Z,0,0,130",
            ]
        ),
        encoding="utf-8",
    )
    camera = tmp_path / "cam.json"
    camera.write_text(
        '{"id":"square","focal_length_mm":20,"sensor_width_mm":20,'
        '"sensor_height_mm":20,"image_width_px":2000,"image_height_px":2000}\n',
        encoding="utf-8",
    )
    result = build_catalog(log, tmp_path / "out", camera_path=camera)
    item = json.loads(result.item_paths[0].read_text(encoding="utf-8"))
    assert item["geometry"]["type"] == "Polygon"
    assert item["properties"]["droplog:agl_m"] == pytest.approx(100)
