"""Catalog files beyond the STAC JSON: GeoJSON, ODM, stale items, stable bytes."""

import json

from droplog2stac.catalog import build_catalog
from droplog2stac.stac import validate_catalog_dir


def test_geojson_odm_and_directory_validation(tmp_path, fixtures):
    result = build_catalog(
        fixtures / "sample.dlog",
        tmp_path / "out",
        camera_path=fixtures / "camera.json",
        title="Synthetic survey",
    )
    assert validate_catalog_dir(result.out_dir) == []
    geojson = json.loads(result.geojson_path.read_text(encoding="utf-8"))
    assert geojson["type"] == "FeatureCollection"
    assert len(geojson["features"]) == 3
    lines = result.odm_path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "EPSG:4326"
    assert len(lines) == 4
    assert lines[1].startswith("IMG_0001.JPG ")
    collection = json.loads(result.collection_path.read_text(encoding="utf-8"))
    assert collection["title"] == "Synthetic survey"
    assert collection["droplog2stac:source_format"] == "drop-log"
    assert collection["droplog2stac:sample_count"] == 3
    assert result.source_format == "drop-log"


def test_second_build_removes_stale_items_and_is_deterministic(tmp_path, fixtures):
    out = tmp_path / "out"
    first = build_catalog(fixtures / "sample.dlog", out, camera_path=fixtures / "camera.json")
    stale = out / "items" / "stale.json"
    stale.write_text("{}\n", encoding="utf-8")
    small = tmp_path / "one.dlog"
    small.write_text(
        "timestamp,lat,lon,alt_m,rel_alt_m,photo\n"
        "2024-06-15T18:00:00Z,0,0,10,10,ONLY.JPG\n",
        encoding="utf-8",
    )
    second = build_catalog(small, out, camera_path=fixtures / "camera.json")
    names = sorted(path.name for path in (out / "items").glob("*.json"))
    assert names == ["ONLY.json"]
    assert second.item_count == 1
    assert not stale.exists()
    again = tmp_path / "again"
    other = tmp_path / "other"
    build_catalog(fixtures / "sample.dlog", again, camera_path=fixtures / "camera.json")
    build_catalog(fixtures / "sample.dlog", other, camera_path=fixtures / "camera.json")
    for name in ("collection.json", "catalog.geojson"):
        assert (again / name).read_bytes() == (other / name).read_bytes()
    left = sorted((again / "items").glob("*.json"))
    right = sorted((other / "items").glob("*.json"))
    assert [path.read_bytes() for path in left] == [path.read_bytes() for path in right]
    assert first.item_count == 3
