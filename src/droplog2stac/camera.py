"""Camera-model loader.

JSON objects and a flat YAML subset (``key: value`` plus ``#`` comments) are
accepted. The model is a pinhole: focal length and sensor size are millimetres,
and sensor width corresponds to the image width in pixels.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from droplog2stac.errors import DroplogError
from droplog2stac.models import CameraModel

_REQUIRED = (
    "id",
    "focal_length_mm",
    "sensor_width_mm",
    "sensor_height_mm",
    "image_width_px",
    "image_height_px",
)


def load_camera(path: Path | str) -> CameraModel:
    """Load a camera model from JSON or flat YAML."""
    source = Path(path)
    if not source.is_file():
        raise DroplogError(f"camera model not found: {source}")
    try:
        text = source.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise DroplogError(f"could not read camera model {source}: {exc.strerror}") from exc
    suffix = source.suffix.lower()
    if suffix == ".json":
        raw = _load_json(text, source)
    elif suffix in {".yaml", ".yml"}:
        raw = _load_flat_yaml(text, source)
    else:
        raise DroplogError(f"{source}: camera model must be .json, .yaml, or .yml")
    return _camera_from_mapping(raw, source)


def _load_json(text: str, source: Path) -> dict:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DroplogError(f"{source}: invalid JSON ({exc.msg})") from exc
    if not isinstance(value, dict):
        raise DroplogError(f"{source}: camera model must be a JSON object")
    return value


def _load_flat_yaml(text: str, source: Path) -> dict:
    data: dict = {}
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if ":" not in line:
            raise DroplogError(f"{source}:{lineno}: expected 'key: value'")
        key, raw_value = line.split(":", 1)
        key = key.strip()
        if not key or re.search(r"\s", key):
            raise DroplogError(f"{source}:{lineno}: invalid key {key!r}")
        data[key] = _parse_scalar(raw_value.strip(), source, lineno)
    return data


def _parse_scalar(value: str, source: Path, lineno: int) -> str | int | float:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    if re.fullmatch(r"[+-]?\d+", value):
        return int(value)
    if re.fullmatch(r"[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?", value) or re.fullmatch(
        r"[+-]?\d+[eE][+-]?\d+", value
    ):
        return float(value)
    if value == "":
        raise DroplogError(f"{source}:{lineno}: missing value")
    return value


def _camera_from_mapping(raw: dict, source: Path) -> CameraModel:
    missing = [name for name in _REQUIRED if raw.get(name) in (None, "")]
    if missing:
        raise DroplogError(f"{source}: camera model is missing {', '.join(missing)}")
    identifier = str(raw["id"]).strip()
    if not identifier:
        raise DroplogError(f"{source}: camera id is empty")
    focal = _positive_float(raw["focal_length_mm"], "focal_length_mm", source)
    width = _positive_float(raw["sensor_width_mm"], "sensor_width_mm", source)
    height = _positive_float(raw["sensor_height_mm"], "sensor_height_mm", source)
    pixels_x = _positive_int(raw["image_width_px"], "image_width_px", source)
    pixels_y = _positive_int(raw["image_height_px"], "image_height_px", source)
    return CameraModel(
        id=identifier,
        focal_length_mm=focal,
        sensor_width_mm=width,
        sensor_height_mm=height,
        image_width_px=pixels_x,
        image_height_px=pixels_y,
    )


def _positive_float(value: object, name: str, source: Path) -> float:
    number = _as_number(value, name, source)
    if number <= 0:
        raise DroplogError(f"{source}: {name} must be positive")
    return number


def _positive_int(value: object, name: str, source: Path) -> int:
    if isinstance(value, bool):
        raise DroplogError(f"{source}: {name} must be a whole number")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and value.is_integer():
        number = int(value)
    elif isinstance(value, str) and re.fullmatch(r"[+]?\d+", value.strip()):
        number = int(value.strip())
    else:
        raise DroplogError(f"{source}: {name} must be a whole number")
    if number <= 0:
        raise DroplogError(f"{source}: {name} must be positive")
    return number


def _as_number(value: object, name: str, source: Path) -> float:
    if isinstance(value, bool) or value is None:
        raise DroplogError(f"{source}: {name} must be a number")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError as exc:
            raise DroplogError(f"{source}: {name} must be a number") from exc
    raise DroplogError(f"{source}: {name} must be a number")
