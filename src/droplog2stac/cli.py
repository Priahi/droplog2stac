"""Command line for droplog2stac."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from droplog2stac.catalog import build_catalog
from droplog2stac.errors import DroplogError
from droplog2stac.stac import validate_catalog_dir
from droplog2stac.version import __version__


def main(argv: list[str] | None = None) -> int:
    """Run the ``droplog2stac`` command. Returns a process exit code."""
    parser = argparse.ArgumentParser(
        prog="droplog2stac",
        description="Convert drone flight logs into STAC catalogs and GeoParquet.",
    )
    parser.add_argument("--version", action="version", version=f"droplog2stac {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    build = commands.add_parser("build", help="Write a STAC catalog and GeoParquet file")
    build.add_argument(
        "--log",
        required=True,
        type=Path,
        help="Flight log: drop-log CSV/JSON, PX4 or ArduPilot CSV, DJI SRT/CSV, GPX, or GeoJSON",
    )
    build.add_argument("--out", required=True, type=Path, help="Output directory")
    build.add_argument("--photos", type=Path, help="Directory of images and JSON sidecars")
    build.add_argument("--camera", type=Path, help="Camera model JSON or flat YAML")
    build.add_argument("--stac-version", default="1.1.0", choices=["1.0.0", "1.1.0"])
    build.add_argument("--collection-id", default="flight")
    build.add_argument("--ground-elevation", type=float, help="Metres, used when the log has no AGL")
    build.add_argument(
        "--clock-offset",
        type=float,
        help="Seconds added to photo timestamps so they match the log clock",
    )
    build.add_argument("--max-delta", type=float, default=2.0, help="Max seconds between a photo and a log sample")
    build.add_argument("--max-gap", type=float, default=5.0, help="Max seconds between samples used for interpolation")
    build.add_argument("--license", default="proprietary", help="SPDX license or 'proprietary'")
    build.add_argument("--title", help="Collection title")
    build.add_argument("--platform", help="Platform name, overriding the log header")

    validate = commands.add_parser("validate", help="Validate a catalog directory")
    validate.add_argument("catalog", type=Path, help="Directory that contains collection.json")

    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            return _build(args)
        if args.command == "validate":
            return _validate(args.catalog)
    except DroplogError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"error: unknown command {args.command}", file=sys.stderr)
    return 2


def _build(args: argparse.Namespace) -> int:
    result = build_catalog(
        args.log,
        args.out,
        photos=args.photos,
        camera_path=args.camera,
        stac_version=args.stac_version,
        collection_id=args.collection_id,
        ground_elevation_m=args.ground_elevation,
        clock_offset_s=args.clock_offset,
        max_delta_s=args.max_delta,
        max_gap_s=args.max_gap,
        license_id=args.license,
        title=args.title,
        platform=args.platform,
    )
    print(f"Wrote {result.item_count} STAC {result.stac_version} items")
    print(f"  {result.collection_path}")
    print(f"  {result.geoparquet_path}")
    print(f"  {result.geojson_path}")
    print(f"  {result.odm_path}")
    return 0


def _validate(catalog: Path) -> int:
    errors = validate_catalog_dir(catalog)
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"Valid catalog: {catalog}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
