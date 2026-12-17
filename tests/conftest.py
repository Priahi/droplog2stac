"""Shared fixtures for the offline catalog tests."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from droplog2stac.models import CameraModel, TelemetrySample

FIXTURES = Path(__file__).parent / "fixtures"
T0 = datetime(2024, 6, 15, 18, 0, tzinfo=timezone.utc)


@pytest.fixture
def fixtures() -> Path:
    return FIXTURES


def square_camera() -> CameraModel:
    return CameraModel(
        id="square",
        focal_length_mm=20,
        sensor_width_mm=20,
        sensor_height_mm=20,
        image_width_px=2000,
        image_height_px=2000,
    )


def wide_camera() -> CameraModel:
    return CameraModel(
        id="wide",
        focal_length_mm=20,
        sensor_width_mm=40,
        sensor_height_mm=20,
        image_width_px=4000,
        image_height_px=2000,
    )


def at(second: float, **overrides) -> TelemetrySample:
    values = {
        "timestamp": T0 + timedelta(seconds=second),
        "lat": 0.0,
        "lon": 0.0,
        "alt_m": 120.0,
        "rel_alt_m": 100.0,
        "roll_deg": 0.0,
        "pitch_deg": 0.0,
        "yaw_deg": 0.0,
    }
    values.update(overrides)
    return TelemetrySample(**values)
