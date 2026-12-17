"""Ground footprints from altitude, attitude, and a pinhole camera.

The vehicle body frame is forward-right-down. Yaw is clockwise from north,
pitch is nose-up, and roll is right-wing-down. Those are the usual aerospace
angles. The camera looks along body +Z (down) when the gimbal angles are
absent. A present gimbal angle replaces the matching airframe angle; a missing
gimbal roll or pitch is level, and a missing gimbal yaw keeps the aircraft yaw.

Image +x points to the right of the vehicle and image +y points down in the
image, so image-up is vehicle-forward. The ground is a flat plane one AGL
below the camera. Offsets are converted to longitude and latitude on a sphere
with the WGS84 semi-major radius. Lens distortion and terrain are left to a
later photogrammetry package; this footprint is the nadir-to-oblique pinhole
outline those packages consume.
"""

from __future__ import annotations

import math

from droplog2stac.models import CameraModel, Footprint, TelemetrySample

WGS84_A_M = 6_378_137.0
MAX_SLANT_M = 8_000.0


def meters_per_degree(lat_deg: float) -> tuple[float, float]:
    """Metres per degree of latitude and longitude at ``lat_deg``."""
    metres = WGS84_A_M * math.pi / 180.0
    return metres, metres * math.cos(math.radians(lat_deg))


def horizontal_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Haversine distance in metres on the same sphere used for footprints."""
    radius = WGS84_A_M
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return 2.0 * radius * math.asin(min(1.0, math.sqrt(a)))


def derive_footprint(
    sample: TelemetrySample,
    camera: CameraModel | None,
    ground_elevation_m: float | None,
) -> Footprint:
    """Project one sample to a polygon footprint or a camera-position point."""
    roll, pitch, yaw = _pointing(sample)
    rotation = _body_to_ned(roll, pitch, yaw)
    boresight = _unit(_matvec(rotation, (0.0, 0.0, 1.0)))
    off_nadir = math.degrees(math.acos(_clamp(boresight[2], -1.0, 1.0)))
    azimuth = _azimuth(boresight, off_nadir)
    agl = _agl(sample, ground_elevation_m)
    gsd = _gsd(camera, agl, off_nadir)
    principal = _principal(sample, rotation, agl)

    def as_point(partial: bool) -> Footprint:
        principal_lat, principal_lon = principal if principal is not None else (sample.lat, sample.lon)
        lon = _round8(sample.lon)
        lat = _round8(sample.lat)
        return Footprint(
            kind="point",
            ring_lonlat=None,
            bbox=(lon, lat, lon, lat),
            latitude=lat,
            longitude=lon,
            principal_lat=_round8(principal_lat),
            principal_lon=_round8(principal_lon),
            off_nadir_deg=off_nadir,
            azimuth_deg=azimuth,
            gsd_m=gsd,
            partial=partial,
            agl_m=agl,
            roll_deg=roll,
            pitch_deg=pitch,
            yaw_deg=yaw,
        )

    if camera is None or agl is None or agl <= 0.0:
        return as_point(False)
    metres_lat, metres_lon = meters_per_degree(sample.lat)
    if metres_lon < 1.0:
        return as_point(True)

    hits: list[tuple[float, float]] = []
    for ray in _corner_rays(camera):
        ned = _matvec(rotation, ray)
        offset = _ground_offset(ned, agl)
        if offset is None:
            continue
        north, east = offset
        lat = sample.lat + north / metres_lat
        lon = sample.lon + east / metres_lon
        if not -90.0 <= lat <= 90.0:
            continue
        hits.append((lon, lat))
    if len(hits) < 3:
        return as_point(True)
    lons = [lon for lon, _ in hits]
    if max(lons) - min(lons) > 90.0 or min(lons) < -180.0 or max(lons) > 180.0:
        return as_point(True)
    rounded = [(_round8(lon), _round8(lat)) for lon, lat in hits]
    if len({point for point in rounded}) < 3:
        return as_point(True)
    ring = tuple(rounded + [rounded[0]])
    if abs(_signed_area(ring)) < 1e-18:
        return as_point(True)
    west = min(point[0] for point in rounded)
    south = min(point[1] for point in rounded)
    east = max(point[0] for point in rounded)
    north = max(point[1] for point in rounded)
    principal_lat, principal_lon = principal if principal is not None else (sample.lat, sample.lon)
    return Footprint(
        kind="footprint",
        ring_lonlat=ring,
        bbox=(_round8(west), _round8(south), _round8(east), _round8(north)),
        latitude=_round8(sample.lat),
        longitude=_round8(sample.lon),
        principal_lat=_round8(principal_lat),
        principal_lon=_round8(principal_lon),
        off_nadir_deg=off_nadir,
        azimuth_deg=azimuth,
        gsd_m=gsd,
        partial=len(hits) < 4,
        agl_m=agl,
        roll_deg=roll,
        pitch_deg=pitch,
        yaw_deg=yaw,
    )


def _pointing(sample: TelemetrySample) -> tuple[float, float, float]:
    gimbal = (sample.gimbal_roll_deg, sample.gimbal_pitch_deg, sample.gimbal_yaw_deg)
    if any(angle is not None for angle in gimbal):
        roll = 0.0 if sample.gimbal_roll_deg is None else sample.gimbal_roll_deg
        pitch = 0.0 if sample.gimbal_pitch_deg is None else sample.gimbal_pitch_deg
        yaw = sample.yaw_deg if sample.gimbal_yaw_deg is None else sample.gimbal_yaw_deg
        return roll, pitch, yaw
    return sample.roll_deg, sample.pitch_deg, sample.yaw_deg


def _agl(sample: TelemetrySample, ground_elevation_m: float | None) -> float | None:
    if sample.rel_alt_m is not None:
        return sample.rel_alt_m
    if ground_elevation_m is not None:
        return sample.alt_m - ground_elevation_m
    return None


def _body_to_ned(roll_deg: float, pitch_deg: float, yaw_deg: float) -> tuple[tuple[float, float, float], ...]:
    """Body-to-NED matrix for yaw, then pitch, then roll."""
    roll = math.radians(roll_deg)
    pitch = math.radians(pitch_deg)
    yaw = math.radians(yaw_deg)
    cr, sr = math.cos(roll), math.sin(roll)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cy, sy = math.cos(yaw), math.sin(yaw)
    rx = (
        (1.0, 0.0, 0.0),
        (0.0, cr, -sr),
        (0.0, sr, cr),
    )
    ry = (
        (cp, 0.0, sp),
        (0.0, 1.0, 0.0),
        (-sp, 0.0, cp),
    )
    rz = (
        (cy, -sy, 0.0),
        (sy, cy, 0.0),
        (0.0, 0.0, 1.0),
    )
    return _matmul(rz, _matmul(ry, rx))


def _corner_rays(camera: CameraModel) -> tuple[tuple[float, float, float], ...]:
    """Body-frame rays for the lower-left, lower-right, upper-right, and upper-left corners."""
    half_w = camera.sensor_width_mm / 2.0
    half_h = camera.sensor_height_mm / 2.0
    focal = camera.focal_length_mm
    corners = ((-half_w, half_h), (half_w, half_h), (half_w, -half_h), (-half_w, -half_h))
    return tuple((-y_down, x_right, focal) for x_right, y_down in corners)


def _ground_offset(ray: tuple[float, float, float], agl: float) -> tuple[float, float] | None:
    down = ray[2]
    if down <= 1e-8:
        return None
    scale = agl / down
    north = ray[0] * scale
    east = ray[1] * scale
    slant = math.sqrt(north * north + east * east + agl * agl)
    if slant > MAX_SLANT_M:
        return None
    return north, east


def _principal(
    sample: TelemetrySample,
    rotation: tuple[tuple[float, float, float], ...],
    agl: float | None,
) -> tuple[float, float] | None:
    if agl is None or agl <= 0.0:
        return None
    metres_lat, metres_lon = meters_per_degree(sample.lat)
    if metres_lon < 1.0:
        return None
    offset = _ground_offset(_matvec(rotation, (0.0, 0.0, 1.0)), agl)
    if offset is None:
        return None
    north, east = offset
    return sample.lat + north / metres_lat, sample.lon + east / metres_lon


def _gsd(camera: CameraModel | None, agl: float | None, off_nadir_deg: float) -> float | None:
    if camera is None or agl is None or agl <= 0.0:
        return None
    cosine = math.cos(math.radians(min(off_nadir_deg, 89.0)))
    if cosine < 1e-3:
        return None
    slant = agl / cosine
    pixel_mm = camera.sensor_width_mm / camera.image_width_px
    return pixel_mm / camera.focal_length_mm * slant


def _azimuth(boresight: tuple[float, float, float], off_nadir_deg: float) -> float | None:
    if off_nadir_deg < 1.0:
        return None
    if math.hypot(boresight[0], boresight[1]) < 1e-8:
        return None
    return math.degrees(math.atan2(boresight[1], boresight[0])) % 360.0


def _matmul(
    left: tuple[tuple[float, float, float], ...],
    right: tuple[tuple[float, float, float], ...],
) -> tuple[tuple[float, float, float], ...]:
    return (
        (
            sum(left[0][k] * right[k][0] for k in range(3)),
            sum(left[0][k] * right[k][1] for k in range(3)),
            sum(left[0][k] * right[k][2] for k in range(3)),
        ),
        (
            sum(left[1][k] * right[k][0] for k in range(3)),
            sum(left[1][k] * right[k][1] for k in range(3)),
            sum(left[1][k] * right[k][2] for k in range(3)),
        ),
        (
            sum(left[2][k] * right[k][0] for k in range(3)),
            sum(left[2][k] * right[k][1] for k in range(3)),
            sum(left[2][k] * right[k][2] for k in range(3)),
        ),
    )


def _matvec(
    matrix: tuple[tuple[float, float, float], ...],
    vector: tuple[float, float, float],
) -> tuple[float, float, float]:
    return (
        sum(matrix[0][col] * vector[col] for col in range(3)),
        sum(matrix[1][col] * vector[col] for col in range(3)),
        sum(matrix[2][col] * vector[col] for col in range(3)),
    )


def _unit(vector: tuple[float, float, float]) -> tuple[float, float, float]:
    norm = math.sqrt(vector[0] ** 2 + vector[1] ** 2 + vector[2] ** 2)
    if norm == 0.0:
        return (0.0, 0.0, 1.0)
    return (vector[0] / norm, vector[1] / norm, vector[2] / norm)


def _signed_area(ring: tuple[tuple[float, float], ...]) -> float:
    area = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:], strict=False):
        area += x1 * y2 - x2 * y1
    return 0.5 * area


def _round8(value: float) -> float:
    return round(value, 8)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
