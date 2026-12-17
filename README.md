# droplog2stac

Drone flights show up as vendor logs. STAC and GeoParquet want one geometry, one time, and a declared CRS. `droplog2stac` reads those logs and writes a catalog you can validate on disk.

Maintained by Parsa Riahi in Toronto.

## Supported inputs

| Input | What it is |
| --- | --- |
| Drop log (`.dlog`, `.csv`, `.txt`, `.json`, `.jsonl`) | Rows of time, position, altitude, and optional attitude or photo name |
| PX4 CSV | `ulog2csv` `vehicle_gps_position`, or `vehicle_global_position` with a `# time_utc:` comment |
| ArduPilot CSV | GPS message export with `TimeUS`, `GWk`, `GMS`, `Lat`, `Lng` |
| DJI SRT | Subtitle sidecar from the aircraft video |
| DJI CSV | Plain CSV with latitude, longitude, height, and a UTC time |
| GPX | Track points, route points, or waypoints with `ele` and `time` |
| GeoJSON | Points, a LineString, or a MultiPoint, each position with a time |

Binary PX4 `.ulg` and ArduPilot `.bin` files are not read. Export the GPS message to CSV first. Encrypted DJI flight records are not decrypted.

A `# key: value` comment is metadata. Angles in a drop log are aerospace angles: yaw clockwise from north, pitch nose-up, roll right-wing-down. The camera looks straight down when the gimbal angles are absent. A gimbal roll or pitch that is present replaces the airframe angle. A missing gimbal yaw keeps the aircraft yaw.

DJI gimbal pitch is different: 0 is the horizon and -90 is nadir. This package stores that pitch as a body angle, where 0 is nadir.

```text
# droplog 1
# platform: survey-quad
# description: Lawn survey
timestamp_utc,lat,lon,alt_m,rel_alt_m,roll_deg,pitch_deg,yaw_deg,photo
2024-06-15T18:00:00Z,43.653226,-79.383184,156.3,80.0,0,0,90,IMG_0001.JPG
```

## Install

```bash
pip install droplog2stac
```

Python 3.11, 3.12, or 3.13. From a checkout:

```bash
pip install -e ".[dev]"
```

## Command line

The fixtures below are in this repository. `--stac-version` is `1.1.0` (field `proj:code`) or `1.0.0` (field `proj:epsg`). `--ground-elevation` is metres above the ellipsoid datum and is used when a row has absolute altitude and no AGL.

```bash
droplog2stac build \
  --log tests/fixtures/survey.gpx \
  --camera tests/fixtures/camera.json \
  --ground-elevation 76.3 \
  --title "Sample survey" \
  --out stac_out
droplog2stac validate stac_out
```

That writes 4 STAC 1.1.0 items. The same command accepts a drop log, a PX4 or ArduPilot CSV, a DJI `.srt` or `.csv`, or a GeoJSON track.

| File | Contents |
| --- | --- |
| `collection.json` | STAC Collection |
| `items/*.json` | One STAC Item per capture |
| `catalog.geojson` | Those items as a GeoJSON FeatureCollection |
| `catalog.parquet` | GeoParquet 1.1, WKB geometry, OGC:CRS84 |
| `odm/geo.txt` | Camera longitude, latitude, altitude, yaw, pitch, roll |

`datetime` on each item is the log time of the pose. `droplog:photo_timestamp` is the camera clock when a photo supplied one. `droplog:match` is `filename` when the log names the photo, `time` when the photo is placed by the clock, and `telemetry` when the row itself is the capture.

## Python

```python
from droplog2stac import build_catalog, parse_log

log = parse_log("tests/fixtures/survey.gpx")
print(log.metadata["source_format"], len(log.samples))

result = build_catalog(
    "tests/fixtures/survey.gpx",
    "stac_out",
    camera_path="tests/fixtures/camera.json",
    ground_elevation_m=76.3,
    title="Sample survey",
)
print(result.item_count, result.collection_path)
```

`parse_log` returns one `FlightLog`. `build_catalog` writes the directory and returns paths plus `source_format`.

Collection fields from that GPX, camera, and ground elevation:

```json
{
  "type": "Collection",
  "stac_version": "1.1.0",
  "id": "flight",
  "title": "Sample survey",
  "description": "Four-point GPX track",
  "license": "proprietary",
  "extent": {
    "spatial": {"bbox": [[-79.38351177, 43.6530679, -79.38279418, 43.65344509]]},
    "temporal": {"interval": [["2024-06-15T18:00:00.000Z", "2024-06-15T18:00:03.000Z"]]}
  },
  "droplog2stac:version": "0.1.0",
  "droplog2stac:source_format": "gpx",
  "droplog2stac:sample_count": 4
}
```

First item, same run. The polygon is the pinhole footprint at 80 m AGL. `proj:code` is `EPSG:4326`. A 1.0.0 item has `proj:epsg` set to `4326` instead.

```json
{
  "type": "Feature",
  "stac_version": "1.1.0",
  "id": "capture-0001",
  "bbox": [-79.38351177, 43.6530679, -79.38285623, 43.6533841],
  "geometry": {
    "type": "Polygon",
    "coordinates": [[
      [-79.38351177, 43.6530679],
      [-79.38285623, 43.6530679],
      [-79.38285623, 43.6533841],
      [-79.38351177, 43.6533841],
      [-79.38351177, 43.6530679]
    ]]
  },
  "properties": {
    "datetime": "2024-06-15T18:00:00.000Z",
    "proj:code": "EPSG:4326",
    "gsd": 0.0132,
    "platform": "gpx",
    "view:off_nadir": 0.0,
    "droplog:agl_m": 80.0,
    "droplog:altitude_m": 156.3,
    "droplog:latitude": 43.653226,
    "droplog:longitude": -79.383184,
    "droplog:geometry": "footprint",
    "droplog:match": "telemetry"
  },
  "assets": {
    "telemetry": {
      "href": "../../tests/fixtures/survey.gpx",
      "type": "application/gpx+xml",
      "roles": ["metadata"]
    }
  }
}
```

`catalog.parquet` carries this `geo` metadata. Geometry is little-endian WKB in column `geometry`. `datetime` is `timestamp[us, tz=UTC]`.

```json
{
  "version": "1.1.0",
  "primary_column": "geometry",
  "columns": {
    "geometry": {
      "encoding": "WKB",
      "geometry_types": ["Polygon"],
      "crs": {"id": {"authority": "OGC", "code": "CRS84"}},
      "edges": "planar",
      "bbox": [-79.38351177, 43.6530679, -79.38279418, 43.65344509]
    }
  }
}
```

## Clocks and footprints

The footprint is a pinhole projection onto flat ground, one AGL below the camera, on a sphere with the WGS84 semi-major radius. Image up is vehicle forward. Ground sample distance is the slant-range size of one pixel along the sensor width.

Photo GPS is used only to estimate one clock offset for the whole flight. The search runs from -120 s to +120 s. The pose on the item comes from the log. Pass `--clock-offset` in seconds to set it yourself. `--photos` is a directory of JPEG files and JSON sidecars.

A corner that misses the ground, or a footprint that would cross the antimeridian, becomes a point at the camera. `droplog:partial_footprint` is true when some corners were dropped.

Tracks with more than 32 samples keep one capture per second, the first and last sample, and the latitude and longitude extremes. The other samples stay on the log so a photo can still be interpolated. `droplog2stac:sample_count` on the collection is the full sample count.

## Camera model

Sensor width lines up with image width. At nadir, ground sample distance in metres is `(sensor_width_mm / image_width_px) / focal_length_mm * agl_m`.

```json
{
  "id": "survey-20mm",
  "focal_length_mm": 20,
  "sensor_width_mm": 13.2,
  "sensor_height_mm": 8.8,
  "image_width_px": 4000,
  "image_height_px": 3000
}
```

The same keys work as flat YAML (`key: value`, with `#` comments).

## Unit notes

PX4 `vehicle_gps_position` latitude and longitude are 1e7 degrees, and altitude is millimetres, when the angles fall outside the degree range. Otherwise altitude is metres. `time_utc_usec` is UTC. `heading` and `cog_rad` are radians unless the value is already in degrees. Rows with `fix_type` below 2 are skipped. A global-position CSV uses decimal degrees and a `# time_utc:` comment. Its `timestamp` column is microseconds since that instant.

ArduPilot `GWk` and `GMS` are GPS week and milliseconds of week. UTC subtracts the leap seconds in effect at that week. The table in the source runs through 2017-01-01, which is 18 seconds, and later dates keep 18 until the table changes. `Alt` is metres. A yaw larger than 360 is centi-degrees. `Status` below 2 is not a fix.

SRT timestamps are read as UTC. Frames with latitude and longitude both at 0 are dropped. GPX points need `ele` and `time`. A GeoJSON position without a time is an error. A missing altitude is stored as 0. A later track row with the same timestamp is dropped. A drop-log CSV with a duplicate timestamp is an error.

## Limitations

- Validation checks the STAC 1.0.0 and 1.1.0 fields this package writes. It does not download JSON Schemas.
- The ground is a flat plane. Terrain and lens distortion are left to a photogrammetry package.
- The clock model is one offset per flight.
- A track that crosses the antimeridian gets a bbox that spans the long way around.
- A continuous log becomes one item per kept sample, not a single LineString item.
- Attitude is whatever the GPS file contains. This package does not merge a separate attitude file.

## Publishing

Tags named `v*` run `.github/workflows/publish.yml`. The job uses the GitHub environment `pypi` and PyPI Trusted Publishing (`pypa/gh-action-pypi-publish`). Create that environment and the PyPI publisher for `https://github.com/Priahi/droplog2stac` before the first tag. Pushing a tag is what publishes. CI does not.

## Development

```bash
pip install -e ".[dev]"
ruff check .
mypy
pytest
python -m build
twine check dist/*
```

## License

Apache-2.0. See `LICENSE`.
