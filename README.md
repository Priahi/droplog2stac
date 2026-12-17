# droplog2stac

Convert drone, drop-log, and edge telemetry captures into validated STAC Items and GeoParquet catalogs.

| Before | After |
| --- | --- |
| A drop log of time, position, altitude, and attitude | One STAC Item per capture, with a ground footprint and bbox |
| Photo clocks that disagree with the autopilot clock | One constant offset, supplied or estimated from photo GPS |
| A folder of captures | `collection.json`, `catalog.geojson`, `catalog.parquet`, and an OpenDroneMap `geo.txt` |

Write-ups and roadmap: [parsariahi.com](https://parsariahi.com)

## What you can read

| Input | Role |
| --- | --- |
| Drop Log CSV (`.dlog`, `.csv`, `.txt`) | Flight or trigger samples |
| JSON Lines (`.jsonl`, `.ndjson`) and JSON arrays | Edge telemetry |
| JPEG EXIF and XMP | Photo time and GPS |
| JSON sidecars | Time and GPS when the image has none |
| Camera JSON, or flat YAML | Focal length and sensor size for the footprint |

PX4 and ArduPilot logs are used by exporting GPS, attitude, and camera-trigger rows into this CSV. The columns are `timestamp`, `lat`, `lon`, `alt_m`, and optionally `rel_alt_m` (or `agl_m`), `roll_deg`, `pitch_deg`, `yaw_deg`, `photo`, `capture`, and `gimbal_roll_deg` / `gimbal_pitch_deg` / `gimbal_yaw_deg`.

```text
# droplog 1
# platform: synthetic-quad
# description: Lawn survey
timestamp_utc,lat,lon,alt_m,rel_alt_m,roll_deg,pitch_deg,yaw_deg,photo
2024-06-15T18:00:00Z,37.422000,-122.084000,130.0,100.0,0,0,90,IMG_0001.JPG
```

A `# key: value` comment is metadata. `ground_elevation_m` is used when a row has absolute altitude and no AGL. Angles are aerospace angles: yaw clockwise from north, pitch nose-up, roll right-wing-down. The camera looks along body down unless gimbal angles are present. A gimbal roll or pitch that is present replaces the airframe angle (a missing one is level); a missing gimbal yaw keeps the aircraft yaw.

## Quick start

```bash
pip install -e ".[dev]"
droplog2stac build \
  --log tests/fixtures/sample.dlog \
  --camera tests/fixtures/camera.json \
  --out stac_out
droplog2stac validate stac_out
```

`--stac-version` is `1.1.0` (with `proj:code`) or `1.0.0` (with `proj:epsg`). `--photos` is a directory of images and sidecars. `--clock-offset` is seconds added to photo timestamps so they match the log. When it is omitted and the photos have GPS, the offset is the value from -120 s to +120 s that best lines those fixes up with the track.

Outputs:

| File | Contents |
| --- | --- |
| `collection.json` | STAC Collection |
| `items/*.json` | One STAC Item per capture |
| `catalog.geojson` | Those items as a GeoJSON FeatureCollection |
| `catalog.parquet` | GeoParquet 1.1, WKB geometry, CRS84 |
| `odm/geo.txt` | Camera position and yaw, pitch, roll for OpenDroneMap |

`datetime` on each item is the log-clock time of the pose. `droplog:photo_timestamp` is the camera clock when a photo supplied one. `droplog:match` is `filename` when the log names the photo, `time` when the photo is placed by the clock, and `telemetry` when the row itself is the capture.

## Accuracy

The footprint is a pinhole projection onto flat ground, one AGL below the camera, on a sphere with the WGS84 semi-major radius. Image up is vehicle forward. Ground sample distance is the slant-range size of one pixel along the sensor width. The clock model is a single offset for the whole flight, searched at 0.01 s after a 0.5 s sweep. Photo GPS is used only to estimate that offset; the pose written on the item comes from the log.

A corner that misses the ground, or a footprint that would cross the antimeridian, becomes a point at the camera. `droplog:partial_footprint` is true when some corners were dropped.

## Contributing a camera model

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

## Development

```bash
pip install -e ".[dev]"
pytest
```

The tests use the synthetic logs in `tests/fixtures` and JPEGs built in memory. They do not download samples or schemas.

## License

Apache-2.0. See `LICENSE`.
