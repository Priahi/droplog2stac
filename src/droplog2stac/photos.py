"""Discover photos and JSON sidecars for a flight.

JPEG files contribute EXIF and XMP. A sidecar named ``<image>.json`` or
``<stem>.json`` in the same directory overrides those fields. A JSON file with
no matching image is itself a capture. Sidecar objects use ``filename``,
``timestamp``, ``lat``, ``lon``, and ``alt_m``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from droplog2stac.errors import DroplogError
from droplog2stac.exif_meta import JpegTags, read_jpeg_tags
from droplog2stac.models import ImageMetadata
from droplog2stac.timeutil import parse_timestamp

_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".tif", ".tiff"}
_JPEG_SUFFIXES = {".jpg", ".jpeg"}


def discover_images(photos: Path | str) -> list[ImageMetadata]:
    """Walk a photos directory and return captures in filename order."""
    root = Path(photos)
    if not root.is_dir():
        raise DroplogError(f"photos directory not found: {root}")
    images: list[Path] = []
    sidecars: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if not name.startswith("."))
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            path = Path(dirpath) / name
            suffix = path.suffix.lower()
            if suffix in _IMAGE_SUFFIXES:
                images.append(path)
            elif suffix == ".json":
                sidecars.append(path)
    paired = _pair_sidecars(images, sidecars)
    found = [_metadata_for_image(image, paired.get(image)) for image in images]
    used = set(paired.values())
    for sidecar in sidecars:
        if sidecar not in used:
            found.append(_metadata_for_sidecar(sidecar))
    found.sort(key=lambda item: item.filename.casefold())
    seen: dict[str, str] = {}
    for item in found:
        key = item.filename.casefold()
        if key in seen:
            raise DroplogError(
                f"duplicate photo name {item.filename!r} (also {seen[key]!r})"
            )
        seen[key] = item.filename
    return found


def _pair_sidecars(images: list[Path], sidecars: list[Path]) -> dict[Path, Path]:
    by_name = {(image.parent, image.name.casefold()): image for image in images}
    paired: dict[Path, Path] = {}
    exact: list[tuple[Path, Path]] = []
    for sidecar in sidecars:
        base = sidecar.name[: -len(".json")]
        image = by_name.get((sidecar.parent, base.casefold()))
        if image is not None:
            exact.append((image, sidecar))
            continue
        for candidate in images:
            if candidate.parent == sidecar.parent and candidate.stem.casefold() == base.casefold():
                paired.setdefault(candidate, sidecar)
                break
    for image, sidecar in exact:
        paired[image] = sidecar
    return paired


def _metadata_for_image(image: Path, sidecar: Path | None) -> ImageMetadata:
    tags = read_jpeg_tags(image) if image.suffix.lower() in _JPEG_SUFFIXES else JpegTags()
    raw = _load_object(sidecar) if sidecar is not None else {}
    filename = _text(raw.get("filename")) or image.name
    timestamp = tags.timestamp
    if sidecar is not None and raw.get("timestamp") not in (None, ""):
        timestamp = parse_timestamp(str(raw["timestamp"]), where=str(sidecar))
    return ImageMetadata(
        filename=filename,
        timestamp=timestamp,
        lat=_override_float(raw, "lat", tags.lat, sidecar),
        lon=_override_float(raw, "lon", tags.lon, sidecar),
        alt_m=_override_float(raw, "alt_m", tags.alt_m, sidecar),
        path=image,
    )


def _metadata_for_sidecar(sidecar: Path) -> ImageMetadata:
    raw = _load_object(sidecar)
    filename = _text(raw.get("filename")) or sidecar.name
    timestamp = None
    if raw.get("timestamp") not in (None, ""):
        timestamp = parse_timestamp(str(raw["timestamp"]), where=str(sidecar))
    if timestamp is None and "lat" not in raw and "lon" not in raw:
        raise DroplogError(f"{sidecar}: sidecar needs a timestamp or a lat/lon")
    return ImageMetadata(
        filename=filename,
        timestamp=timestamp,
        lat=_override_float(raw, "lat", None, sidecar),
        lon=_override_float(raw, "lon", None, sidecar),
        alt_m=_override_float(raw, "alt_m", None, sidecar),
        path=sidecar,
    )


def _load_object(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise DroplogError(f"{path}: invalid JSON ({exc.msg})") from exc
    except OSError as exc:
        raise DroplogError(f"could not read {path}: {exc.strerror}") from exc
    if not isinstance(value, dict):
        raise DroplogError(f"{path}: sidecar must be a JSON object")
    return value


def _override_float(raw: dict, key: str, fallback: float | None, path: Path | None) -> float | None:
    if key not in raw or raw[key] in (None, ""):
        return fallback
    try:
        return float(raw[key])
    except (TypeError, ValueError) as exc:
        where = path if path is not None else "sidecar"
        raise DroplogError(f"{where}: {key} is not a number") from exc


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
