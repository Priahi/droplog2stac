"""Data types shared by the parser, geometry, and catalog builder."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class CameraModel:
    """Pinhole camera. Sensor width lines up with image width."""

    id: str
    focal_length_mm: float
    sensor_width_mm: float
    sensor_height_mm: float
    image_width_px: int
    image_height_px: int


@dataclass(frozen=True)
class TelemetrySample:
    """One vehicle or trigger sample from a drop log."""

    timestamp: datetime
    lat: float
    lon: float
    alt_m: float
    rel_alt_m: float | None = None
    roll_deg: float = 0.0
    pitch_deg: float = 0.0
    yaw_deg: float = 0.0
    photo: str | None = None
    capture: bool = False
    gimbal_roll_deg: float | None = None
    gimbal_pitch_deg: float | None = None
    gimbal_yaw_deg: float | None = None


@dataclass(frozen=True)
class FlightLog:
    """A parsed drop log, sorted by timestamp."""

    samples: tuple[TelemetrySample, ...]
    metadata: dict[str, str]
    source: str


@dataclass(frozen=True)
class ImageMetadata:
    """A photo or JSON sidecar discovered next to a flight."""

    filename: str
    timestamp: datetime | None = None
    lat: float | None = None
    lon: float | None = None
    alt_m: float | None = None
    path: Path | None = None


@dataclass(frozen=True)
class Footprint:
    """Ground geometry for one capture.

    ``kind`` is ``footprint`` when the image corners meet flat ground, and
    ``point`` when the catalog keeps only the camera position. Angles are the
    camera pointing actually used (gimbal angles when the log has them).
    """

    kind: str
    ring_lonlat: tuple[tuple[float, float], ...] | None
    bbox: tuple[float, float, float, float]
    latitude: float
    longitude: float
    principal_lat: float
    principal_lon: float
    off_nadir_deg: float
    azimuth_deg: float | None
    gsd_m: float | None
    partial: bool
    agl_m: float | None
    roll_deg: float
    pitch_deg: float
    yaw_deg: float


@dataclass(frozen=True)
class SyncedCapture:
    """A capture joined to a pose on the log clock."""

    pose: TelemetrySample
    filename: str | None
    photo_timestamp: datetime | None
    photo_lat: float | None
    photo_lon: float | None
    photo_alt_m: float | None
    clock_offset_s: float
    match: str
    source_path: Path | None
