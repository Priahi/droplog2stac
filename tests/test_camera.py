"""Camera model loader tests."""

import pytest

from droplog2stac.camera import load_camera
from droplog2stac.errors import DroplogError


def test_json_and_yaml_match(fixtures):
    json_camera = load_camera(fixtures / "camera.json")
    yaml_camera = load_camera(fixtures / "camera.yaml")
    assert json_camera == yaml_camera
    assert json_camera.id == "survey-20mm"
    assert json_camera.image_width_px == 4000
    assert json_camera.focal_length_mm == pytest.approx(20)


def test_missing_field(tmp_path):
    path = tmp_path / "cam.json"
    path.write_text('{"id": "x", "focal_length_mm": 20}\n', encoding="utf-8")
    with pytest.raises(DroplogError, match="missing"):
        load_camera(path)


def test_nonpositive_focal_and_bad_suffix(tmp_path):
    path = tmp_path / "cam.yaml"
    path.write_text(
        "id: x\nfocal_length_mm: 0\nsensor_width_mm: 1\nsensor_height_mm: 1\n"
        "image_width_px: 10\nimage_height_px: 10\n",
        encoding="utf-8",
    )
    with pytest.raises(DroplogError, match="positive"):
        load_camera(path)
    other = tmp_path / "cam.txt"
    other.write_text("id: x\n", encoding="utf-8")
    with pytest.raises(DroplogError, match="json"):
        load_camera(other)
