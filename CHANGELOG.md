# Changelog

## 0.1.0

First public release.

- Drop-log CSV, JSON, and JSON Lines become STAC 1.0.0 or 1.1.0 Items and a Collection, plus GeoJSON and GeoParquet 1.1 (CRS84, WKB geometry).
- PX4 `vehicle_gps_position` and `vehicle_global_position` CSV, ArduPilot GPS CSV, DJI SRT and CSV, GPX, and GeoJSON tracks use the same catalog path.
- Photo EXIF, XMP, and JSON sidecars sync to the log with one clock offset.
- A pinhole footprint uses aerospace attitude and an optional camera model.
- Continuous tracks longer than 32 samples keep one capture per second, the endpoints, and the latitude and longitude extremes. Every sample remains available for photo sync.
- GitHub Actions tests Python 3.11, 3.12, and 3.13. Tags named `v*` publish to PyPI with Trusted Publishing.
