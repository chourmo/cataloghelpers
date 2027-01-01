"""Check of the CRS and precision of the geometries of GeoParquet files."""

import json
from pathlib import Path

import pyarrow.parquet as pq

from .settings import GeometrySettings

SAMPLE = 1000
"""Geometries read in the first row group of a file to check the precision."""
# longitudes and latitudes of WGS 84: the axis order does not matter in GeoParquet
_WGS84 = {"OGC:CRS84", "EPSG:4326"}


def _code(column: dict) -> str | None:
    """CRS of a GeoParquet column as ``AUTHORITY:CODE``, None if unknown."""
    if "crs" not in column:
        return "OGC:CRS84"  # GeoParquet: longitudes and latitudes
    crs = column["crs"]
    if crs is None:
        return None
    if "id" in crs:
        return f"{crs['id']['authority']}:{crs['id']['code']}"
    try:
        import pyproj
    except ImportError:
        return None
    authority = pyproj.CRS.from_json_dict(crs).to_authority()
    return ":".join(authority) if authority else None


def _same(stored: str, wanted: str) -> bool:
    stored, wanted = stored.upper(), wanted.upper()
    return stored == wanted or {stored, wanted} <= _WGS84


def _is_finer(file: "pq.ParquetFile", name: str, precision: float) -> bool:
    """True if some sampled coordinates are not on the grid of the precision."""
    import numpy as np
    import shapely

    if not file.num_row_groups:
        return False
    values = file.read_row_group(0, columns=[name])[name].combine_chunks()
    step = max(1, len(values) // SAMPLE)
    sample = values[::step].to_numpy(zero_copy_only=False)
    steps = shapely.get_coordinates(shapely.from_wkb(sample)) / precision
    return bool((np.abs(steps - np.round(steps)) > 0.01).any())


def check_geometries(files: list[Path], expected: GeometrySettings, add) -> None:
    """Reports the geometry columns in another CRS than expected, or with
    coordinates finer than the expected precision."""
    if expected.crs is None and expected.precision is None:
        return
    for f in files:
        if f.suffix.lower() != ".parquet":
            continue
        try:
            file = pq.ParquetFile(f)
        except Exception:  # noqa: BLE001 - unreadable files are reported elsewhere
            continue
        with file:
            geo = (file.schema_arrow.metadata or {}).get(b"geo")
            if geo is None:
                continue  # reported by the geoparquet rule
            try:
                for name, column in json.loads(geo)["columns"].items():
                    stored = _code(column)
                    if expected.crs is not None and (
                        stored is None or not _same(stored, expected.crs)
                    ):
                        add(
                            f,
                            "crs",
                            f"Column '{name}' is in {stored or 'an unknown CRS'}, "
                            f"not {expected.crs}.",
                        )
                        continue  # the precision is in the unit of the CRS
                    if expected.precision is None or column.get("encoding") != "WKB":
                        continue
                    if _is_finer(file, name, expected.precision):
                        add(
                            f,
                            "precision",
                            f"Column '{name}' has coordinates finer than "
                            f"{expected.precision:g}.",
                        )
            except ImportError:
                add(f, "precision", "Precision not checked: install shapely.")
                return
            except Exception as e:  # noqa: BLE001 - any invalid metadata or value
                add(f, "geoparquet", f"Geometries cannot be checked: {e}")
