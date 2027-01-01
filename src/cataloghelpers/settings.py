"""The settings of a catalog, in ``catalog.yaml`` at its root, and the CRS and
precision of the geometries they give to the datasets."""

import re
from dataclasses import dataclass
from pathlib import Path

from .metadata import MetadataError, load_metadata

SETTINGS_FILE = "catalog.yaml"
SETTINGS_VERSION = 1
SETTINGS_KEYS = ("metadata_version", "geometry")
_CRS = re.compile(r"[A-Za-z]+:[A-Za-z0-9]+")


@dataclass(frozen=True)
class GeometrySettings:
    """CRS and precision expected of the geometries of a dataset.

    Attributes:
        crs (str or None): ``"EPSG:2154"``; None if nothing is expected.
        precision (float or None): Grid of the coordinates, in the unit of the
            CRS (0.01 for a centimetre in Lambert 93); None if nothing is
            expected.
    """

    crs: str | None = None
    precision: float | None = None


def validate_geometry(value) -> list[str]:
    """Problems of a ``geometry`` block, of the settings or of a dataset."""
    if not isinstance(value, dict):
        return ["'geometry' must be a mapping"]
    problems = []
    unknown = set(value) - {"crs", "precision"}
    if unknown:
        problems.append(
            f"'geometry': unknown keys {', '.join(sorted(map(str, unknown)))}"
        )
    crs = value.get("crs")
    if crs is not None and not (isinstance(crs, str) and _CRS.fullmatch(crs)):
        problems.append("'geometry': 'crs' must be a code such as EPSG:2154")
    precision = value.get("precision")
    if precision is not None and not (
        isinstance(precision, (int, float))
        and not isinstance(precision, bool)
        and 0 < precision < float("inf")
    ):
        problems.append("'geometry': 'precision' must be a positive number")
    return problems


def load_settings(root: Path) -> dict:
    """The validated content of ``catalog.yaml``; empty without the file.

    Raises:
        MetadataError: If the file is invalid.
    """
    path = root / SETTINGS_FILE
    if not path.is_file():
        return {}
    data = load_metadata(path)
    problems = []
    unknown = set(data) - set(SETTINGS_KEYS)
    if unknown:
        problems.append(f"unknown keys: {', '.join(sorted(map(str, unknown)))}")
    if data.get("metadata_version") != SETTINGS_VERSION:
        problems.append(f"'metadata_version' must be {SETTINGS_VERSION}")
    if "geometry" in data:
        problems += validate_geometry(data["geometry"])
    if problems:
        raise MetadataError(path, problems)
    return data


def geometry_settings(settings: dict, metadata: dict | None) -> GeometrySettings:
    """The geometry settings of a dataset: those of the catalog, replaced key by
    key by the ``geometry`` block of its metadata (``null`` lifts a default).

    A dataset in another CRS does not inherit the precision, whose unit is that
    of the CRS: it gives its own.
    """
    default = settings.get("geometry") or {}
    own = (metadata or {}).get("geometry") or {}
    crs = own.get("crs", default.get("crs"))
    other = "crs" in own and str(own["crs"]).upper() != str(default.get("crs")).upper()
    precision = own.get("precision", None if other else default.get("precision"))
    return GeometrySettings(crs, precision)
