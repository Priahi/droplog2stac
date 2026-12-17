"""Open flight-log formats, end to end through STAC and GeoParquet."""

import json
from datetime import datetime, timedelta, timezone

import pyarrow as pa
import pytest

from droplog2stac.catalog import build_catalog
from droplog2stac.errors import DroplogError
from droplog2stac.geoparquet import read_geoparquet
from droplog2stac.parser import parse_log
from droplog2stac.stac import validate_catalog_dir
from droplog2stac.timeutil import format_timestamp
from droplog2stac.wkb import decode_wkb

T0 = datetime(2024, 6, 15, 18, 0, tzinfo=timezone.utc)
LATS = (43.653226, 43.653246, 43.653266, 43.653286)
LONS = (-79.383184, -79.383164, -79.383144, -79.383124)

OPEN_LOGS = (
    "px4_vehicle_gps.csv",
    "ardupilot_gps.csv",
    "dji_flight.csv",
    "dji_flight.srt",
    "survey.gpx",
    "track.geojson",
)
GROUNDED = {"px4_vehicle_gps.csv", "survey.gpx"}


def test_open_logs_share_the_survey_track(fixtures):
    for name in OPEN_LOGS:
        log = parse_log(fixtures / name)
        assert len(log.samples) == 4, name
        assert log.samples[0].timestamp == T0
        assert [sample.lat for sample in log.samples] == pytest.approx(LATS)
        assert [sample.lon for sample in log.samples] == pytest.approx(LONS)
        assert all(sample.capture for sample in log.samples)


def test_px4_scales_units_and_skips_a_missing_fix(fixtures):
    log = parse_log(fixtures / "px4_vehicle_gps.csv")
    assert log.metadata["source_format"] == "px4-gps"
    assert log.metadata["platform"] == "px4"
    assert log.samples[0].alt_m == pytest.approx(156.3)
    assert log.samples[0].yaw_deg == pytest.approx(90.0)
    assert log.samples[2].yaw_deg == pytest.approx(92.0)
    assert log.samples[0].rel_alt_m is None


def test_ardupilot_gps_week_and_relative_alt(fixtures):
    log = parse_log(fixtures / "ardupilot_gps.csv")
    assert log.metadata["source_format"] == "ardupilot-gps"
    assert log.samples[0].alt_m == pytest.approx(156.3)
    assert log.samples[0].rel_alt_m == pytest.approx(80.0)
    assert log.samples[0].yaw_deg == pytest.approx(90.0)
    assert log.samples[-1].timestamp == T0 + timedelta(seconds=3)


def test_dji_gimbal_pitch_zero_is_nadir(fixtures):
    csv_log = parse_log(fixtures / "dji_flight.csv")
    srt_log = parse_log(fixtures / "dji_flight.srt")
    assert csv_log.metadata["source_format"] == "dji-csv"
    assert srt_log.metadata["source_format"] == "dji-srt"
    for log in (csv_log, srt_log):
        assert log.samples[0].gimbal_pitch_deg == pytest.approx(0.0)
        assert log.samples[0].gimbal_yaw_deg == pytest.approx(90.0)
        assert log.samples[0].rel_alt_m == pytest.approx(80.0)
        assert log.samples[0].alt_m == pytest.approx(156.3)


def test_gpx_and_geojson_metadata(fixtures):
    gpx = parse_log(fixtures / "survey.gpx")
    geojson = parse_log(fixtures / "track.geojson")
    assert gpx.metadata["source_format"] == "gpx"
    assert gpx.metadata["description"] == "Four-point GPX track"
    assert geojson.metadata["source_format"] == "geojson"
    assert geojson.metadata["name"] == "sample-survey"
    assert geojson.samples[0].rel_alt_m == pytest.approx(80.0)


@pytest.mark.parametrize("name", OPEN_LOGS)
@pytest.mark.parametrize("version", ["1.0.0", "1.1.0"])
def test_open_logs_build_schema_valid_catalogs(tmp_path, fixtures, name, version):
    kwargs = {"stac_version": version, "camera_path": fixtures / "camera.json"}
    if name in GROUNDED:
        kwargs["ground_elevation_m"] = 76.3
    result = build_catalog(fixtures / name, tmp_path / version / name, **kwargs)
    assert result.item_count == 4
    assert result.source_format
    assert validate_catalog_dir(result.out_dir) == []
    collection = json.loads(result.collection_path.read_text(encoding="utf-8"))
    assert collection["stac_version"] == version
    assert collection["droplog2stac:sample_count"] == 4
    assert collection["droplog2stac:source_format"] == result.source_format
    assert collection["extent"]["temporal"]["interval"][0] == [
        format_timestamp(T0),
        format_timestamp(T0 + timedelta(seconds=3)),
    ]
    meta, table = read_geoparquet(result.geoparquet_path)
    column = meta["columns"]["geometry"]
    assert meta["version"] == "1.1.0"
    assert column["encoding"] == "WKB"
    assert column["crs"] == {"id": {"authority": "OGC", "code": "CRS84"}}
    assert column["geometry_types"] == ["Polygon"]
    assert table.num_rows == 4
    assert table.schema.field("datetime").type == pa.timestamp("us", tz="UTC")
    west = min(item_bbox(result, index)[0] for index in range(4))
    south = min(item_bbox(result, index)[1] for index in range(4))
    east = max(item_bbox(result, index)[2] for index in range(4))
    north = max(item_bbox(result, index)[3] for index in range(4))
    assert column["bbox"][0] == pytest.approx(west)
    assert column["bbox"][1] == pytest.approx(south)
    assert column["bbox"][2] == pytest.approx(east)
    assert column["bbox"][3] == pytest.approx(north)
    for index, item_path in enumerate(result.item_paths):
        item = json.loads(item_path.read_text(encoding="utf-8"))
        if version == "1.1.0":
            assert item["properties"]["proj:code"] == "EPSG:4326"
            assert "proj:epsg" not in item["properties"]
        else:
            assert item["properties"]["proj:epsg"] == 4326
            assert "proj:code" not in item["properties"]
        assert item["properties"]["datetime"] == format_timestamp(T0 + timedelta(seconds=index))
        assert item["bbox"][0] <= item["bbox"][2]
        assert item["bbox"][1] <= item["bbox"][3]
        decoded = decode_wkb(table.column("geometry")[index].as_py())
        assert decoded == item["geometry"]
        assert table.column("bbox_west")[index].as_py() == pytest.approx(item["bbox"][0])
        assert table.column("bbox_north")[index].as_py() == pytest.approx(item["bbox"][3])
        assert table.column("datetime")[index].as_py() == T0 + timedelta(seconds=index)


def item_bbox(result, index: int) -> list[float]:
    item = json.loads(result.item_paths[index].read_text(encoding="utf-8"))
    return item["bbox"]


def test_srt_catalog_is_nadir(tmp_path, fixtures):
    result = build_catalog(
        fixtures / "dji_flight.srt",
        tmp_path / "out",
        camera_path=fixtures / "camera.json",
    )
    item = json.loads(result.item_paths[0].read_text(encoding="utf-8"))
    assert item["geometry"]["type"] == "Polygon"
    assert item["properties"]["view:off_nadir"] == pytest.approx(0.0, abs=1e-6)
    assert item["properties"]["droplog:agl_m"] == pytest.approx(80.0)


def test_dense_track_thins_items_and_keeps_the_extent(tmp_path):
    path = tmp_path / "dense.gpx"
    points = []
    for index in range(40):
        moment = T0 + timedelta(milliseconds=index * 100)
        lat = 43.65 + index * 1e-5
        lon = -79.38 - index * 1e-5
        points.append(
            f'<trkpt lat="{lat:.6f}" lon="{lon:.6f}">'
            f"<ele>100</ele><time>{format_timestamp(moment)}</time></trkpt>"
        )
    path.write_text(
        '<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1">'
        f"<trk><trkseg>{''.join(points)}</trkseg></trk></gpx>",
        encoding="utf-8",
    )
    log = parse_log(path)
    assert len(log.samples) == 40
    assert sum(sample.capture for sample in log.samples) == 5
    result = build_catalog(path, tmp_path / "out")
    assert result.item_count == 5
    collection = json.loads(result.collection_path.read_text(encoding="utf-8"))
    assert collection["droplog2stac:sample_count"] == 40
    box = collection["extent"]["spatial"]["bbox"][0]
    assert box[0] <= -79.38 - 39e-5 + 1e-6
    assert box[2] >= -79.38 - 1e-6
    assert box[1] <= 43.65 + 1e-6
    assert box[3] >= 43.65 + 39e-5 - 1e-6
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "A.json").write_text(
        '{"filename": "A.JPG", "timestamp": "2024-06-15T18:00:00.500Z"}\n',
        encoding="utf-8",
    )
    synced = build_catalog(path, tmp_path / "synced", photos=photos, clock_offset_s=0)
    assert synced.item_count == 1
    item = json.loads(synced.item_paths[0].read_text(encoding="utf-8"))
    assert item["properties"]["droplog:latitude"] == pytest.approx(43.65005)


def test_gps_leap_second_before_2017(tmp_path):
    moment = datetime(2016, 6, 15, 18, 0, tzinfo=timezone.utc)
    week, millis = _gps_parts(moment, leap=17)
    path = tmp_path / "old.csv"
    path.write_text(
        "TimeUS,Status,GMS,GWk,Lat,Lng,Alt\n"
        f"1,3,{millis},{week},43.65,-79.38,100\n",
        encoding="utf-8",
    )
    assert parse_log(path).samples[0].timestamp == moment


def test_centidegree_yaw_prefixed_px4_and_feet(tmp_path):
    yaw = tmp_path / "yaw.csv"
    yaw.write_text(
        "TimeUS,Status,GMS,GWk,Lat,Lng,Alt,Yaw\n"
        "1,3,583218000,2318,43.65,-79.38,100,9000\n",
        encoding="utf-8",
    )
    assert parse_log(yaw).samples[0].yaw_deg == pytest.approx(90.0)

    px4 = tmp_path / "merged.csv"
    px4.write_text(
        "vehicle_gps_position_0.time_utc_usec,vehicle_gps_position_0.lat,"
        "vehicle_gps_position_0.lon,vehicle_gps_position_0.alt,vehicle_gps_position_0.fix_type\n"
        "1718474400000000,436532260,-793831840,156300,3\n",
        encoding="utf-8",
    )
    sample = parse_log(px4).samples[0]
    assert sample.lat == pytest.approx(43.653226)
    assert sample.alt_m == pytest.approx(156.3)

    feet = tmp_path / "osd.csv"
    feet.write_text(
        "OSD.latitude,OSD.longitude,OSD.height [ft],OSD.altitude [ft],CUSTOM.updateTime [utc]\n"
        "43.653226,-79.383184,262.467191601,512.79527559,2024-06-15T18:00:00Z\n",
        encoding="utf-8",
    )
    osd = parse_log(feet).samples[0]
    assert osd.rel_alt_m == pytest.approx(80.0)
    assert osd.alt_m == pytest.approx(156.3)
    assert osd.timestamp == T0


def test_px4_global_position_uses_the_time_comment(tmp_path):
    path = tmp_path / "global.csv"
    path.write_text(
        "# time_utc: 2024-06-15T18:00:00Z\n"
        "timestamp,lat,lon,alt,dist_bottom,yaw\n"
        "0,43.653226,-79.383184,156.3,80,1.5707963267948966\n"
        "1000000,43.653246,-79.383164,156.5,80.2,1.5707963267948966\n",
        encoding="utf-8",
    )
    log = parse_log(path)
    assert log.metadata["source_format"] == "px4-global"
    assert log.samples[1].timestamp == T0 + timedelta(seconds=1)
    assert log.samples[0].rel_alt_m == pytest.approx(80.0)
    assert log.samples[0].yaw_deg == pytest.approx(90.0)


def test_linestring_geojson_and_duplicate_timestamp(tmp_path):
    path = tmp_path / "line.geojson"
    path.write_text(
        json.dumps(
            {
                "type": "Feature",
                "properties": {
                    "times": ["2024-06-15T18:00:00Z", "2024-06-15T18:00:01Z"],
                    "rel_alt_m": 80,
                },
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        [-79.383184, 43.653226, 156.3],
                        [-79.383164, 43.653246, 156.5],
                    ],
                },
            }
        ),
        encoding="utf-8",
    )
    log = parse_log(path)
    assert len(log.samples) == 2
    assert log.samples[0].rel_alt_m == pytest.approx(80.0)
    assert log.metadata["source_format"] == "geojson"

    dup = tmp_path / "dup.csv"
    dup.write_text(
        "time_utc_usec,lat,lon,alt,fix_type\n"
        "1718474400000000,436532260,-793831840,156300,3\n"
        "1718474400000000,436532460,-793831840,156300,3\n"
        "1718474410000000,436532460,-793831640,156500,3\n",
        encoding="utf-8",
    )
    parsed = parse_log(dup)
    assert len(parsed.samples) == 2
    assert parsed.samples[0].lat == pytest.approx(43.653226)


def test_track_errors(tmp_path):
    numeric = tmp_path / "unix.csv"
    numeric.write_text("timestamp,lat,lon,alt\n1718474400,43.6,-79.3,100\n", encoding="utf-8")
    with pytest.raises(DroplogError, match="UTC anchor"):
        parse_log(numeric)

    missing_week = tmp_path / "noweek.csv"
    missing_week.write_text("TimeUS,Lat,Lng,Alt\n1,43.6,-79.3,100\n", encoding="utf-8")
    with pytest.raises(DroplogError, match="GWk"):
        parse_log(missing_week)

    nofix = tmp_path / "nofix.csv"
    nofix.write_text(
        "time_utc_usec,lat,lon,alt,fix_type\n1718474400000000,436532260,-793831840,156300,0\n",
        encoding="utf-8",
    )
    with pytest.raises(DroplogError, match="no GPS samples"):
        parse_log(nofix)

    srt = tmp_path / "notime.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:00,033\n[latitude: 43.6] [longitude: -79.3]\n", encoding="utf-8")
    with pytest.raises(DroplogError, match="absolute timestamp"):
        parse_log(srt)

    gpx = tmp_path / "notime.gpx"
    gpx.write_text(
        '<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
        '<trkpt lat="43.6" lon="-79.3"><ele>1</ele></trkpt>'
        "</trkseg></trk></gpx>",
        encoding="utf-8",
    )
    with pytest.raises(DroplogError, match="missing time"):
        parse_log(gpx)

    line = tmp_path / "notime.geojson"
    line.write_text(
        '{"type":"LineString","coordinates":[[-79.3,43.6,1],[-79.2,43.7,1]]}\n',
        encoding="utf-8",
    )
    with pytest.raises(DroplogError, match="times"):
        parse_log(line)

    crs = tmp_path / "web.geojson"
    crs.write_text(
        '{"type":"Feature","crs":{"type":"name","properties":{"name":"EPSG:3857"}},'
        '"geometry":{"type":"Point","coordinates":[-79.3,43.6]},'
        '"properties":{"time":"2024-06-15T18:00:00Z"}}\n',
        encoding="utf-8",
    )
    with pytest.raises(DroplogError, match="EPSG:4326"):
        parse_log(crs)


def test_legacy_srt_caption(tmp_path):
    path = tmp_path / "old.srt"
    path.write_text(
        "1\n00:00:00,000 --> 00:00:00,033\n"
        "GPS(43.653226,-79.383184,156.3) BAROMETER:80.0\n"
        "2024.06.15 18:00:00\n",
        encoding="utf-8",
    )
    sample = parse_log(path).samples[0]
    assert sample.timestamp == T0
    assert sample.lat == pytest.approx(43.653226)
    assert sample.alt_m == pytest.approx(156.3)
    assert sample.rel_alt_m == pytest.approx(80.0)


def _gps_parts(moment: datetime, leap: int) -> tuple[int, int]:
    gps = moment.timestamp() - 315964800 + leap
    week = int(gps // 604800)
    millis = int(round((gps % 604800) * 1000))
    return week, millis
