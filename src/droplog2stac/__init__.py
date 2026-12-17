"""Convert drop logs and edge telemetry into STAC catalogs and GeoParquet."""

from droplog2stac.catalog import BuildResult, build_catalog
from droplog2stac.parser import parse_log
from droplog2stac.stac import validate_catalog_dir
from droplog2stac.version import __version__

__all__ = [
    "BuildResult",
    "build_catalog",
    "parse_log",
    "validate_catalog_dir",
    "__version__",
]
