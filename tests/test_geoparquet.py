"""GeoParquet catalog contents."""

import json

from droplog2stac.catalog import build_catalog
from droplog2stac.geoparquet import read_geoparquet
from droplog2stac.wkb import decode_wkb


def test_fixture_geoparquet_matches_items(tmp_path, fixtures):
    result = build_catalog(
        fixtures / "sample.dlog",
        tmp_path / "out",
        camera_path=fixtures / "camera.json",
    )
    meta, table = read_geoparquet(result.geoparquet_path)
    assert meta["version"] == "1.1.0"
    assert meta["primary_column"] == "geometry"
    column = meta["columns"]["geometry"]
    assert column["encoding"] == "WKB"
    assert column["crs"]["id"] == {"authority": "OGC", "code": "CRS84"}
    assert column["geometry_types"] == ["Polygon"]
    assert column["edges"] == "planar"
    assert table.num_rows == 3
    ids = table.column("id").to_pylist()
    assert ids == ["IMG_0001", "IMG_0002", "IMG_0003"]
    for index, item_path in enumerate(result.item_paths):
        item = json.loads(item_path.read_text(encoding="utf-8"))
        decoded = decode_wkb(table.column("geometry")[index].as_py())
        assert decoded["type"] == item["geometry"]["type"]
        assert decoded["coordinates"] == item["geometry"]["coordinates"]


def test_point_catalog_without_a_camera(tmp_path, fixtures):
    result = build_catalog(fixtures / "edge.jsonl", tmp_path / "out")
    meta, table = read_geoparquet(result.geoparquet_path)
    assert meta["columns"]["geometry"]["geometry_types"] == ["Point"]
    assert table.num_rows == 2
    assert decode_wkb(table.column("geometry")[0].as_py())["type"] == "Point"
