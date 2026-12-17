"""Drop-log and edge-telemetry parser tests."""

from datetime import datetime, timezone

import pytest

from droplog2stac.errors import DroplogError
from droplog2stac.parser import parse_log
from droplog2stac.timeutil import parse_timestamp


def test_sample_fixture(fixtures):
    log = parse_log(fixtures / "sample.dlog")
    assert log.metadata["platform"] == "synthetic-quad"
    assert log.metadata["droplog"] == "1"
    assert log.metadata["description"].startswith("Deterministic")
    assert len(log.samples) == 3
    assert log.samples[0].photo == "IMG_0001.JPG"
    assert log.samples[0].lat == pytest.approx(37.422)
    assert log.samples[0].rel_alt_m == pytest.approx(100)
    assert log.samples[0].yaw_deg == pytest.approx(90)
    assert log.samples[0].capture is True
    assert log.samples[0].timestamp == datetime(2024, 6, 15, 18, 0, tzinfo=timezone.utc)


def test_edge_jsonl(fixtures):
    log = parse_log(fixtures / "edge.jsonl")
    assert log.metadata["platform"] == "edge-node"
    assert len(log.samples) == 2
    assert log.samples[1].lat == pytest.approx(45.0001)
    assert log.samples[0].yaw_deg == pytest.approx(180)


def test_aliases_comments_and_sort(tmp_path):
    path = tmp_path / "track.csv"
    path.write_text(
        "\n".join(
            [
                "# platform: sorter",
                "latitude,longitude,altitude,heading,time,trigger",
                "1.0,2.0,10,90,2024-06-15T18:00:02Z,0",
                "0.5,2.5,11,10,2024-06-15T18:00:00Z,yes",
                "",
            ]
        ),
        encoding="utf-8",
    )
    log = parse_log(path)
    assert [sample.lat for sample in log.samples] == pytest.approx([0.5, 1.0])
    assert log.samples[0].capture is True
    assert log.samples[1].capture is False
    assert log.samples[0].yaw_deg == pytest.approx(10)
    assert log.metadata["platform"] == "sorter"


def test_offset_timestamp_converts_to_utc():
    moment = parse_timestamp("2024-06-15T11:00:00-07:00", where="test")
    assert moment == datetime(2024, 6, 15, 18, 0, tzinfo=timezone.utc)


def test_json_array_and_gimbal(tmp_path):
    path = tmp_path / "edge.json"
    path.write_text(
        """
        {"platform": "pod", "samples": [
          {"timestamp": "2024-06-15T18:00:00Z", "lat": 10, "lon": 20, "alt_m": 5,
           "gimbal_pitch_deg": -3, "gimbal_roll_deg": 1}
        ]}
        """,
        encoding="utf-8",
    )
    sample = parse_log(path).samples[0]
    assert sample.gimbal_pitch_deg == pytest.approx(-3)
    assert sample.gimbal_yaw_deg is None
    assert parse_log(path).metadata["platform"] == "pod"


def test_missing_column(tmp_path):
    path = tmp_path / "bad.dlog"
    path.write_text("timestamp,lat,lon\n2024-06-15T18:00:00Z,1,2\n", encoding="utf-8")
    with pytest.raises(DroplogError, match="missing alt_m"):
        parse_log(path)


def test_bad_timestamp_and_number(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("timestamp,lat,lon,alt_m\nyesterday,1,2,3\n", encoding="utf-8")
    with pytest.raises(DroplogError, match="ISO-8601"):
        parse_log(path)
    path.write_text("timestamp,lat,lon,alt_m\n2024-06-15T18:00:00Z,north,2,3\n", encoding="utf-8")
    with pytest.raises(DroplogError, match="not a number"):
        parse_log(path)


def test_duplicate_timestamp_and_range(tmp_path):
    path = tmp_path / "dup.csv"
    path.write_text(
        "timestamp,lat,lon,alt_m\n"
        "2024-06-15T18:00:00Z,1,2,3\n"
        "2024-06-15T18:00:01Z,1,2,3\n"
        "2024-06-15T18:00:00Z,1,2,4\n",
        encoding="utf-8",
    )
    with pytest.raises(DroplogError, match="duplicate timestamp"):
        parse_log(path)
    path.write_text(
        "timestamp,lat,lon,alt_m\n2024-06-15T18:00:00Z,91,2,3\n",
        encoding="utf-8",
    )
    with pytest.raises(DroplogError, match="outside"):
        parse_log(path)


def test_empty_and_missing_file(tmp_path):
    path = tmp_path / "empty.dlog"
    path.write_text("   \n", encoding="utf-8")
    with pytest.raises(DroplogError, match="empty"):
        parse_log(path)
    with pytest.raises(DroplogError, match="not found"):
        parse_log(tmp_path / "missing.dlog")
