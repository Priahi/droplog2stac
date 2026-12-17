"""Join photos to drop-log poses.

Filename matches use the log row that names the photo. Other photos are placed
by adding one constant clock offset to the photo timestamp and interpolating
the log. The offset is the value passed in, or a search from -120 s to +120 s
that lines photo GPS up with the track. Rows with no photo are captures only
when no photos directory was given.
"""

from __future__ import annotations

import bisect
from datetime import datetime, timedelta

from droplog2stac.errors import DroplogError
from droplog2stac.geometry import horizontal_m
from droplog2stac.models import FlightLog, ImageMetadata, SyncedCapture, TelemetrySample
from droplog2stac.timeutil import format_timestamp


def sync_captures(
    log: FlightLog,
    images: list[ImageMetadata] | None,
    *,
    clock_offset_s: float | None,
    max_delta_s: float,
    max_gap_s: float,
) -> list[SyncedCapture]:
    """Return captures in time order."""
    if max_delta_s < 0 or max_gap_s < 0:
        raise DroplogError("max delta and max gap must be zero or positive")
    named = _index_named_photos(log)
    if images is not None:
        captures = _captures_with_photos(
            log,
            images,
            named,
            clock_offset_s=clock_offset_s,
            max_delta_s=max_delta_s,
            max_gap_s=max_gap_s,
        )
    else:
        captures = _captures_from_log(log)
    if not captures:
        raise DroplogError(f"{log.source}: no captures to write")
    captures.sort(key=lambda capture: (capture.pose.timestamp, capture.filename or ""))
    return captures


def estimate_clock_offset(
    samples: tuple[TelemetrySample, ...] | list[TelemetrySample],
    images: list[ImageMetadata],
) -> float:
    """Seconds to add to photo timestamps so they line up with the log.

    Photos without a timestamp and a GPS fix are ignored. With no located
    photos the offset is 0. Equal scores keep the offset closest to zero.
    """
    located = [
        image
        for image in images
        if image.timestamp is not None and image.lat is not None and image.lon is not None
    ]
    if not located:
        return 0.0
    best_offset = 0.0
    best_key: tuple | None = None
    for offset in _frange(-120.0, 120.0, 0.5):
        key = _offset_key(samples, located, offset)
        if key is None:
            continue
        if best_key is None or key < best_key:
            best_key = key
            best_offset = offset
    if best_key is None:
        return 0.0
    refined = best_offset
    refined_key = best_key
    for offset in _frange(best_offset - 0.5, best_offset + 0.5, 0.01):
        key = _offset_key(samples, located, offset)
        if key is None:
            continue
        if key < refined_key:
            refined_key = key
            refined = offset
    return refined


def pose_for_time(
    samples: tuple[TelemetrySample, ...] | list[TelemetrySample],
    when: datetime,
    max_delta_s: float,
    max_gap_s: float,
) -> TelemetrySample | None:
    """Interpolate a pose, or snap to the nearest sample inside ``max_delta_s``."""
    if not samples:
        return None
    index = bisect.bisect_left(samples, when, key=lambda sample: sample.timestamp)
    candidates: list[int] = []
    if index < len(samples):
        candidates.append(index)
    if index > 0:
        candidates.append(index - 1)
    nearest = min(candidates, key=lambda item: abs((samples[item].timestamp - when).total_seconds()))
    delta = abs((samples[nearest].timestamp - when).total_seconds())
    if delta > max_delta_s:
        return None
    if 0 < index < len(samples) and samples[index - 1].timestamp <= when <= samples[index].timestamp:
        gap = (samples[index].timestamp - samples[index - 1].timestamp).total_seconds()
        if gap <= max_gap_s:
            interpolated = interpolate_pose(samples, when)
            if interpolated is not None:
                return interpolated
    return samples[nearest]


def interpolate_pose(
    samples: tuple[TelemetrySample, ...] | list[TelemetrySample],
    when: datetime,
) -> TelemetrySample | None:
    """Linear pose at ``when``. Times outside the log return ``None``."""
    if not samples or when < samples[0].timestamp or when > samples[-1].timestamp:
        return None
    index = bisect.bisect_left(samples, when, key=lambda sample: sample.timestamp)
    if samples[index].timestamp == when:
        return samples[index]
    left = samples[index - 1]
    right = samples[index]
    span = (right.timestamp - left.timestamp).total_seconds()
    if span <= 0:
        return left
    fraction = (when - left.timestamp).total_seconds() / span
    return _lerp_sample(left, right, fraction, when)


def _captures_with_photos(
    log: FlightLog,
    images: list[ImageMetadata],
    named: dict[str, TelemetrySample],
    *,
    clock_offset_s: float | None,
    max_delta_s: float,
    max_gap_s: float,
) -> list[SyncedCapture]:
    by_filename = {image.filename.casefold(): image for image in images}
    captures: list[SyncedCapture] = []
    used: set[int] = set()
    for key, sample in named.items():
        image = by_filename.get(key)
        if image is not None:
            used.add(id(image))
        captures.append(_from_filename(sample, image))
    remaining = [image for image in images if id(image) not in used]
    if clock_offset_s is not None:
        offset = clock_offset_s
    elif remaining:
        offset = estimate_clock_offset(log.samples, remaining)
    else:
        offset = 0.0
    for image in remaining:
        captures.append(_from_time(log, image, offset, max_delta_s, max_gap_s))
    return captures


def _captures_from_log(log: FlightLog) -> list[SyncedCapture]:
    explicit = [sample for sample in log.samples if sample.photo or sample.capture]
    rows = explicit if explicit else list(log.samples)
    captures: list[SyncedCapture] = []
    for sample in rows:
        if sample.photo:
            captures.append(_from_filename(sample, None))
        else:
            captures.append(_from_telemetry(sample))
    return captures


def _index_named_photos(log: FlightLog) -> dict[str, TelemetrySample]:
    named: dict[str, TelemetrySample] = {}
    for sample in log.samples:
        if not sample.photo:
            continue
        key = sample.photo.casefold()
        if key in named:
            raise DroplogError(f"duplicate photo name in {log.source}: {sample.photo}")
        named[key] = sample
    return named


def _from_filename(sample: TelemetrySample, image: ImageMetadata | None) -> SyncedCapture:
    return SyncedCapture(
        pose=sample,
        filename=sample.photo,
        photo_timestamp=None if image is None else image.timestamp,
        photo_lat=None if image is None else image.lat,
        photo_lon=None if image is None else image.lon,
        photo_alt_m=None if image is None else image.alt_m,
        clock_offset_s=0.0,
        match="filename",
        source_path=None if image is None else image.path,
    )


def _from_time(
    log: FlightLog,
    image: ImageMetadata,
    offset: float,
    max_delta_s: float,
    max_gap_s: float,
) -> SyncedCapture:
    if image.timestamp is None:
        raise DroplogError(f"{image.filename} has no timestamp and is not named in the log")
    aligned = image.timestamp + timedelta(seconds=offset)
    pose = pose_for_time(log.samples, aligned, max_delta_s, max_gap_s)
    if pose is None:
        raise DroplogError(
            f"no telemetry within {max_delta_s:g}s of {image.filename} at {format_timestamp(aligned)}"
        )
    return SyncedCapture(
        pose=pose,
        filename=image.filename,
        photo_timestamp=image.timestamp,
        photo_lat=image.lat,
        photo_lon=image.lon,
        photo_alt_m=image.alt_m,
        clock_offset_s=offset,
        match="time",
        source_path=image.path,
    )


def _from_telemetry(sample: TelemetrySample) -> SyncedCapture:
    return SyncedCapture(
        pose=sample,
        filename=sample.photo,
        photo_timestamp=None,
        photo_lat=None,
        photo_lon=None,
        photo_alt_m=None,
        clock_offset_s=0.0,
        match="telemetry",
        source_path=None,
    )


def _lerp_sample(left: TelemetrySample, right: TelemetrySample, fraction: float, when: datetime) -> TelemetrySample:
    return TelemetrySample(
        timestamp=when,
        lat=_lerp(left.lat, right.lat, fraction),
        lon=_lerp(left.lon, right.lon, fraction),
        alt_m=_lerp(left.alt_m, right.alt_m, fraction),
        rel_alt_m=_lerp_optional(left.rel_alt_m, right.rel_alt_m, fraction, angular=False),
        roll_deg=_lerp_angle(left.roll_deg, right.roll_deg, fraction),
        pitch_deg=_lerp_angle(left.pitch_deg, right.pitch_deg, fraction),
        yaw_deg=_lerp_angle(left.yaw_deg, right.yaw_deg, fraction),
        photo=None,
        capture=True,
        gimbal_roll_deg=_lerp_optional(left.gimbal_roll_deg, right.gimbal_roll_deg, fraction, angular=True),
        gimbal_pitch_deg=_lerp_optional(left.gimbal_pitch_deg, right.gimbal_pitch_deg, fraction, angular=True),
        gimbal_yaw_deg=_lerp_optional(left.gimbal_yaw_deg, right.gimbal_yaw_deg, fraction, angular=True),
    )


def _offset_key(
    samples: tuple[TelemetrySample, ...] | list[TelemetrySample],
    images: list[ImageMetadata],
    offset: float,
) -> tuple | None:
    errors: list[float] = []
    for image in images:
        if image.timestamp is None or image.lat is None or image.lon is None:
            continue
        aligned = image.timestamp + timedelta(seconds=offset)
        pose = interpolate_pose(samples, aligned)
        if pose is None:
            continue
        errors.append(horizontal_m(image.lat, image.lon, pose.lat, pose.lon))
    if not errors:
        return None
    return (-len(errors), _median(errors), abs(offset), offset)


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return 0.5 * (ordered[mid - 1] + ordered[mid])


def _frange(start: float, stop: float, step: float) -> list[float]:
    count = int(round((stop - start) / step))
    return [round(start + index * step, 10) for index in range(count + 1)]


def _lerp(left: float, right: float, fraction: float) -> float:
    return left + (right - left) * fraction


def _lerp_angle(left: float, right: float, fraction: float) -> float:
    delta = (right - left + 180.0) % 360.0 - 180.0
    return (left + delta * fraction) % 360.0


def _lerp_optional(left: float | None, right: float | None, fraction: float, *, angular: bool) -> float | None:
    if left is None and right is None:
        return None
    if left is None:
        return right
    if right is None:
        return left
    if angular:
        return _lerp_angle(left, right, fraction)
    return _lerp(left, right, fraction)
