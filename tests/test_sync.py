"""Time sync and capture selection."""

from datetime import timedelta

import pytest

from droplog2stac.errors import DroplogError
from droplog2stac.models import FlightLog, ImageMetadata
from droplog2stac.sync import estimate_clock_offset, sync_captures
from tests.conftest import T0, at


def _log(samples, source="track.dlog"):
    return FlightLog(samples=tuple(samples), metadata={}, source=source)


def test_filename_match_uses_the_log_pose():
    sample = at(0, lat=1.0, lon=2.0, photo="IMG.JPG")
    image = ImageMetadata(
        filename="img.jpg",
        timestamp=T0 + timedelta(hours=1),
        lat=9.0,
        lon=9.0,
    )
    captures = sync_captures(_log([sample]), [image], clock_offset_s=None, max_delta_s=2, max_gap_s=5)
    assert len(captures) == 1
    assert captures[0].match == "filename"
    assert captures[0].pose.lat == pytest.approx(1.0)
    assert captures[0].clock_offset_s == 0


def test_time_match_interpolates_between_samples():
    samples = [at(0, lat=0.0), at(4, lat=1.0)]
    image = ImageMetadata(filename="A.JPG", timestamp=T0 + timedelta(seconds=2))
    captures = sync_captures(_log(samples), [image], clock_offset_s=0, max_delta_s=2, max_gap_s=5)
    assert captures[0].match == "time"
    assert captures[0].pose.lat == pytest.approx(0.5)
    assert captures[0].pose.timestamp == T0 + timedelta(seconds=2)


def test_offset_estimate_recovers_a_fast_photo_clock():
    samples = [at(second, lon=second * 0.0001, rel_alt_m=None) for second in range(0, 21)]
    image = ImageMetadata(
        filename="A.JPG",
        timestamp=T0 + timedelta(seconds=15),
        lat=0.0,
        lon=0.001,
    )
    offset = estimate_clock_offset(samples, [image])
    assert offset == pytest.approx(-5.0, abs=0.02)
    captures = sync_captures(_log(samples), [image], clock_offset_s=None, max_delta_s=2, max_gap_s=5)
    assert captures[0].pose.lon == pytest.approx(0.001, abs=1e-6)


def test_stationary_track_keeps_a_zero_offset():
    samples = [at(second, lat=5, lon=6) for second in range(0, 21)]
    image = ImageMetadata(filename="A.JPG", timestamp=T0 + timedelta(seconds=10), lat=5, lon=6)
    assert estimate_clock_offset(samples, [image]) == pytest.approx(0.0, abs=1e-9)


def test_capture_flag_selects_rows_and_plain_logs_keep_every_row():
    flagged = _log([at(0, capture=False), at(1, capture=True), at(2)])
    selected = sync_captures(flagged, None, clock_offset_s=None, max_delta_s=2, max_gap_s=5)
    assert len(selected) == 1
    assert selected[0].match == "telemetry"
    plain = _log([at(0), at(1), at(2)])
    assert len(sync_captures(plain, None, clock_offset_s=None, max_delta_s=2, max_gap_s=5)) == 3


def test_photos_directory_does_not_emit_every_track_point():
    samples = [at(second) for second in range(5)]
    image = ImageMetadata(filename="A.JPG", timestamp=T0 + timedelta(seconds=3))
    captures = sync_captures(_log(samples), [image], clock_offset_s=0, max_delta_s=2, max_gap_s=5)
    assert len(captures) == 1
    assert captures[0].filename == "A.JPG"


def test_photo_outside_the_window_is_an_error():
    image = ImageMetadata(filename="A.JPG", timestamp=T0 + timedelta(seconds=30))
    with pytest.raises(DroplogError, match="no telemetry"):
        sync_captures(_log([at(0), at(1)]), [image], clock_offset_s=0, max_delta_s=2, max_gap_s=5)


def test_duplicate_photo_name_is_an_error():
    log = _log([at(0, photo="A.JPG"), at(1, photo="a.jpg")])
    with pytest.raises(DroplogError, match="duplicate photo"):
        sync_captures(log, None, clock_offset_s=None, max_delta_s=2, max_gap_s=5)
