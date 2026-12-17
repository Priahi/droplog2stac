"""Footprint and bounding-box tests with independent metre checks."""

import math

import pytest

from droplog2stac.geometry import WGS84_A_M, derive_footprint, meters_per_degree
from tests.conftest import at, square_camera, wide_camera


def _span_m(footprint, lat=0.0):
    metres_lat, metres_lon = meters_per_degree(lat)
    width = (footprint.bbox[2] - footprint.bbox[0]) * metres_lon
    height = (footprint.bbox[3] - footprint.bbox[1]) * metres_lat
    return width, height


def _principal_m(footprint, lat=0.0, lon=0.0):
    metres_lat, metres_lon = meters_per_degree(lat)
    north = (footprint.principal_lat - lat) * metres_lat
    east = (footprint.principal_lon - lon) * metres_lon
    return north, east


def _area(ring):
    total = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:], strict=False):
        total += x1 * y2 - x2 * y1
    return 0.5 * total


def test_nadir_square_is_100m_across_and_ccw():
    footprint = derive_footprint(at(0), square_camera(), None)
    width, height = _span_m(footprint)
    assert footprint.kind == "footprint"
    assert footprint.partial is False
    assert width == pytest.approx(100, abs=0.05)
    assert height == pytest.approx(100, abs=0.05)
    assert _principal_m(footprint) == pytest.approx((0, 0), abs=0.05)
    assert footprint.gsd_m == pytest.approx(0.05, rel=1e-6)
    assert footprint.off_nadir_deg == pytest.approx(0, abs=1e-6)
    assert footprint.azimuth_deg is None
    assert footprint.ring_lonlat[0] == footprint.ring_lonlat[-1]
    assert _area(footprint.ring_lonlat) > 0
    assert footprint.bbox[0] == min(point[0] for point in footprint.ring_lonlat[:-1])
    assert footprint.bbox[2] == max(point[0] for point in footprint.ring_lonlat[:-1])


def test_spherical_scale_matches_wgs84_radius():
    metres_lat, metres_lon = meters_per_degree(0)
    assert metres_lat == pytest.approx(WGS84_A_M * math.pi / 180.0)
    assert metres_lon == pytest.approx(metres_lat)


def test_yaw_90_swaps_a_rectangular_footprint():
    level = derive_footprint(at(0, yaw_deg=0), wide_camera(), None)
    turned = derive_footprint(at(0, yaw_deg=90), wide_camera(), None)
    level_width, level_height = _span_m(level)
    turned_width, turned_height = _span_m(turned)
    assert level_width == pytest.approx(200, abs=0.05)
    assert level_height == pytest.approx(100, abs=0.05)
    assert turned_width == pytest.approx(100, abs=0.05)
    assert turned_height == pytest.approx(200, abs=0.05)
    assert _area(turned.ring_lonlat) > 0


def test_pitch_shifts_the_principal_point_north():
    footprint = derive_footprint(at(0, pitch_deg=30), square_camera(), None)
    north, east = _principal_m(footprint)
    assert north == pytest.approx(100 * math.tan(math.radians(30)), abs=0.05)
    assert east == pytest.approx(0, abs=0.05)
    assert footprint.off_nadir_deg == pytest.approx(30, abs=1e-6)
    assert footprint.azimuth_deg == pytest.approx(0, abs=1e-4)


def test_roll_shifts_the_principal_point_west():
    footprint = derive_footprint(at(0, roll_deg=30), square_camera(), None)
    north, east = _principal_m(footprint)
    assert north == pytest.approx(0, abs=0.05)
    assert east == pytest.approx(-100 * math.tan(math.radians(30)), abs=0.05)
    assert footprint.azimuth_deg == pytest.approx(270, abs=1e-4)


def test_gimbal_replaces_airframe_roll():
    footprint = derive_footprint(at(0, roll_deg=30, gimbal_roll_deg=0, gimbal_pitch_deg=0), square_camera(), None)
    assert _principal_m(footprint) == pytest.approx((0, 0), abs=0.05)
    assert footprint.off_nadir_deg == pytest.approx(0, abs=1e-6)


def test_horizon_roll_falls_back_to_a_point():
    footprint = derive_footprint(at(0, roll_deg=90), square_camera(), None)
    assert footprint.kind == "point"
    assert footprint.partial is True
    assert footprint.off_nadir_deg == pytest.approx(90, abs=1e-6)
    assert footprint.bbox[0] == footprint.bbox[2]


def test_missing_agl_camera_or_negative_agl_is_a_point():
    no_agl = derive_footprint(at(0, rel_alt_m=None), square_camera(), None)
    assert no_agl.kind == "point"
    assert no_agl.partial is False
    assert no_agl.gsd_m is None
    no_camera = derive_footprint(at(0), None, None)
    assert no_camera.kind == "point" and no_camera.gsd_m is None
    below = derive_footprint(at(0, rel_alt_m=None, alt_m=10), square_camera(), 25)
    assert below.kind == "point" and below.partial is False


def test_dateline_crossing_uses_the_camera_point():
    footprint = derive_footprint(at(0, lon=179.9998), square_camera(), None)
    assert footprint.kind == "point"
    assert footprint.partial is True
    assert footprint.longitude == pytest.approx(179.9998)
