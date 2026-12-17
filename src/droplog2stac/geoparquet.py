"""GeoParquet catalog writer.

Rows store the same footprint or camera point as the STAC Item, encoded as
little-endian WKB. File metadata follows GeoParquet 1.1 with a CRS84 (longitude,
latitude) column named ``geometry``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from droplog2stac.errors import DroplogError

_COLUMNS = (
    "id",
    "datetime",
    "geometry",
    "bbox_west",
    "bbox_south",
    "bbox_east",
    "bbox_north",
    "latitude",
    "longitude",
    "altitude_m",
    "rel_altitude_m",
    "roll_deg",
    "pitch_deg",
    "yaw_deg",
    "off_nadir_deg",
    "azimuth_deg",
    "gsd_m",
    "platform",
    "asset_href",
    "stac_version",
    "geometry_kind",
    "partial_footprint",
    "collection",
)


def write_geoparquet(path: Path | str, rows: list[dict]) -> None:
    """Write ``rows`` to a GeoParquet file."""
    if not rows:
        raise DroplogError("cannot write an empty GeoParquet catalog")
    missing = [name for name in _COLUMNS if name not in rows[0]]
    if missing:
        raise DroplogError(f"GeoParquet row is missing {', '.join(missing)}")
    schema = pa.schema(
        [
            pa.field("id", pa.string(), nullable=False),
            pa.field("datetime", pa.timestamp("us", tz="UTC"), nullable=False),
            pa.field("geometry", pa.binary(), nullable=False),
            pa.field("bbox_west", pa.float64(), nullable=False),
            pa.field("bbox_south", pa.float64(), nullable=False),
            pa.field("bbox_east", pa.float64(), nullable=False),
            pa.field("bbox_north", pa.float64(), nullable=False),
            pa.field("latitude", pa.float64(), nullable=False),
            pa.field("longitude", pa.float64(), nullable=False),
            pa.field("altitude_m", pa.float64(), nullable=False),
            pa.field("rel_altitude_m", pa.float64(), nullable=True),
            pa.field("roll_deg", pa.float64(), nullable=False),
            pa.field("pitch_deg", pa.float64(), nullable=False),
            pa.field("yaw_deg", pa.float64(), nullable=False),
            pa.field("off_nadir_deg", pa.float64(), nullable=False),
            pa.field("azimuth_deg", pa.float64(), nullable=True),
            pa.field("gsd_m", pa.float64(), nullable=True),
            pa.field("platform", pa.string(), nullable=False),
            pa.field("asset_href", pa.string(), nullable=False),
            pa.field("stac_version", pa.string(), nullable=False),
            pa.field("geometry_kind", pa.string(), nullable=False),
            pa.field("partial_footprint", pa.bool_(), nullable=False),
            pa.field("collection", pa.string(), nullable=False),
        ]
    )
    columns = {name: [row[name] for row in rows] for name in _COLUMNS}
    table = pa.Table.from_pydict(columns, schema=schema)
    metadata = dict(table.schema.metadata or {})
    metadata[b"geo"] = json.dumps(_geo_metadata(rows), sort_keys=True, separators=(",", ":")).encode("utf-8")
    table = table.replace_schema_metadata(metadata)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, destination, compression="zstd")


def read_geoparquet(path: Path | str) -> tuple[dict, pa.Table]:
    """Read GeoParquet metadata and the table."""
    source = Path(path)
    try:
        schema = pq.read_schema(source)
    except (OSError, pa.ArrowInvalid) as exc:
        raise DroplogError(f"could not read {source}: {exc}") from exc
    raw = (schema.metadata or {}).get(b"geo")
    if raw is None:
        raise DroplogError(f"{source}: missing GeoParquet 'geo' metadata")
    try:
        meta = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise DroplogError(f"{source}: GeoParquet metadata is not JSON") from exc
    return meta, pq.read_table(source)


def _geo_metadata(rows: list[dict]) -> dict:
    kinds = sorted({"Polygon" if row["geometry_kind"] == "footprint" else "Point" for row in rows})
    west = min(float(row["bbox_west"]) for row in rows)
    south = min(float(row["bbox_south"]) for row in rows)
    east = max(float(row["bbox_east"]) for row in rows)
    north = max(float(row["bbox_north"]) for row in rows)
    return {
        "version": "1.1.0",
        "primary_column": "geometry",
        "columns": {
            "geometry": {
                "encoding": "WKB",
                "geometry_types": kinds,
                "crs": {"id": {"authority": "OGC", "code": "CRS84"}},
                "edges": "planar",
                "orientation": "counterclockwise",
                "bbox": [west, south, east, north],
            }
        },
    }
