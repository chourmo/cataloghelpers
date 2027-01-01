"""The ``metadata.yaml`` file of a dataset: written by hand, read here.

Keys are in English and keep the meaning of their STAC equivalent, so that
``collection.json`` can be generated mechanically (see ``stac.py``).
"""

import datetime as dt
import re
from pathlib import Path, PurePath

import provenancehelpers as ph
import yaml

from .names import Category
from .partitioning import validate_partitioning
from .styles import validate_styles

METADATA_FILE = "metadata.yaml"
METADATA_VERSION = 1

REQUIRED_KEYS = ("metadata_version", "title", "description", "license")
OPTIONAL_KEYS = (
    "providers",
    "via",
    "keywords",
    "derived_from",
    "temporal",
    "documentation",
    "notes",
    "download",
    "retention",
    "partitioning",
    "columns",
    "styles",
    "geometry",
)
PROVIDER_ROLES = frozenset({"producer", "licensor", "processor", "host"})
"""The provider roles of STAC."""

TEMPLATE = """\
# Metadata of the dataset, read by cataloghelpers (keys aligned on STAC).
metadata_version: 1
title: Title of the dataset
description: >
  What the dataset contains, its coverage and its main limits.
license: other              # an SPDX identifier (etalab-2.0, ODbL-1.0...) or other
providers:                  # roles: producer, licensor, processor, host
  - name: Producer
    roles: [producer]
    url: https://example.org
# via: https://example.org/page-of-the-dataset
# keywords: [roads]
# derived_from:             # datasets this one is made from: theme/category/dataset
#   - Theme/Sources/dataset
# temporal: [2026-01-01, null]   # when there is no ISO edition folder
# documentation:            # files of the dataset folder that document it
#   - documentation.pdf
# notes: >
#   Method, update frequency.
# download: {}              # reserved for urbandata-fr
# retention: {keep: 1}      # Sources: editions kept by purge(); needs download
#                           # or {max_size: 20 GB}: a cache without editions
# partitioning:             # Data: partition keys computed from a column
#   year: {column: date, transform: year}   # identity, year, month or day
# columns:                  # documentation of the columns (see columns_template())
#   length: {description: Length of the section, unit: m}
#   facility:
#     description: Type of cycling facility
#     values: {P: Path, L: Lane}   # codes and their labels
#     source_column: FACILITY      # name in the source
#   # identifiers of something described elsewhere, and their year; types: commune
#   # (13055), commune_arrondissement (13201), commune_or_arrondissement (both),
#   # department, region, epci, iris, troncon_bdtopo, batiment_bdtopo,
#   # batiment_rnb, voie_ban, adresse_ban, or a type defined by a dataset
#   insee: {description: Commune, reference: commune, reference_edition: "2026"}
#   code: {description: Code, defines: commune}   # one row per commune
# geometry:                 # Data: replaces the defaults of catalog.yaml
#   crs: EPSG:4326          # of another CRS, the precision is not inherited
#   precision: 0.0000001    # grid of the coordinates, in the unit of the CRS
# styles:                   # QGIS styles, .qml files of the _styles folder
#   width: {file: width.qml, default: true, description: Width of the street}
"""
"""Content written by ``Dataset.write_metadata_template()``."""


class MetadataError(ValueError):
    """An invalid ``metadata.yaml`` file; ``problems`` lists the messages."""

    def __init__(self, path: Path, problems: list[str]):
        self.path = path
        self.problems = problems
        super().__init__(f"Invalid '{path}': " + "; ".join(problems))


def load_metadata(path: Path) -> dict:
    """Reads a ``metadata.yaml`` file, without validating it.

    Raises:
        MetadataError: If the file is not YAML, or not a mapping.
    """
    try:
        with path.open(encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise MetadataError(path, [f"not valid YAML: {e}"]) from None
    if not isinstance(data, dict):
        raise MetadataError(path, ["the file must be a mapping of keys"])
    return data


def to_datetime(value) -> str | None:
    """A date, datetime or ISO string as an RFC 3339 UTC string (STAC)."""
    if value is None:
        return None
    if isinstance(value, str):
        value = (
            dt.datetime.fromisoformat(value)
            if "T" in value
            else (dt.date.fromisoformat(value))
        )
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None:
            value = value.astimezone(dt.UTC).replace(tzinfo=None)
        return value.isoformat(timespec="seconds") + "Z"
    if isinstance(value, dt.date):
        return f"{value.isoformat()}T00:00:00Z"
    raise ValueError(f"'{value}' is not a date")


def _is_str_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and v for v in value)


def validate_metadata(data: dict) -> list[str]:
    """Returns the problems of metadata read from a ``metadata.yaml`` file.

    Only the content is checked; the existence of the datasets of
    ``derived_from`` and of the ``documentation`` files is checked by
    ``Catalog.check()``.
    """
    problems = []
    for key in REQUIRED_KEYS:
        if key not in data:
            problems.append(f"'{key}' is required")
    unknown = set(data) - set(REQUIRED_KEYS) - set(OPTIONAL_KEYS)
    if unknown:
        problems.append(f"unknown keys: {', '.join(sorted(unknown))}")

    if "metadata_version" in data and data["metadata_version"] != METADATA_VERSION:
        problems.append(f"'metadata_version' must be {METADATA_VERSION}")
    for key in ("title", "description", "license", "notes"):
        if key in data and not (isinstance(data[key], str) and data[key].strip()):
            problems.append(f"'{key}' must be a non-empty text")

    providers = data.get("providers")
    if providers is not None:
        if not isinstance(providers, list):
            problems.append("'providers' must be a list")
        else:
            for i, p in enumerate(providers, 1):
                if not isinstance(p, dict) or not isinstance(p.get("name"), str):
                    problems.append(f"provider {i} must have a 'name'")
                    continue
                extra = set(p) - {"name", "roles", "url", "description"}
                if extra:
                    problems.append(
                        f"provider {i}: unknown keys {', '.join(sorted(extra))}"
                    )
                roles = p.get("roles", [])
                if not _is_str_list(roles) or not set(roles) <= PROVIDER_ROLES:
                    problems.append(
                        f"provider {i}: roles must be among "
                        f"{', '.join(sorted(PROVIDER_ROLES))}"
                    )

    via = data.get("via")
    if via is not None and not (
        isinstance(via, str) and via.startswith(("http://", "https://"))
    ):
        problems.append("'via' must be an http(s) URL")

    for key in ("keywords", "documentation"):
        if key in data and not _is_str_list(data[key]):
            problems.append(f"'{key}' must be a list of texts")
    for name in data.get("documentation") or []:
        if isinstance(name, str):
            path = PurePath(name)
            if path.anchor or ".." in path.parts:
                problems.append(f"documentation '{name}' must be inside the dataset")

    derived = data.get("derived_from")
    if derived is not None:
        if not _is_str_list(derived):
            problems.append("'derived_from' must be a list of texts")
        else:
            for ref in derived:
                try:
                    parse_reference(ref)
                except ValueError as e:
                    problems.append(str(e))

    temporal = data.get("temporal")
    if temporal is not None:
        try:
            if not isinstance(temporal, list) or len(temporal) != 2:
                raise ValueError
            start, end = (to_datetime(v) for v in temporal)
            if start is None and end is None:
                raise ValueError
            if start and end and start > end:
                problems.append("'temporal': the start is after the end")
        except ValueError:
            problems.append(
                "'temporal' must be [start, end], ISO dates, one of them may be null"
            )

    if "download" in data and not isinstance(data["download"], dict):
        problems.append("'download' must be a mapping")

    if "retention" in data and not _is_retention(data["retention"]):
        problems.append(
            "'retention' must be {keep: N}, N the editions kept (1 or more), "
            "or {max_size: S}, S a size such as 20 GB or a number of bytes"
        )

    if "partitioning" in data:
        problems += validate_partitioning(data["partitioning"])
    if "columns" in data:
        problems += ph.validate_columns(data["columns"])
    if "styles" in data:
        problems += validate_styles(data["styles"])
    if "geometry" in data:
        from .settings import validate_geometry

        problems += validate_geometry(data["geometry"])
    return problems


SIZE_UNITS = {"B": 1, "KB": 10**3, "MB": 10**6, "GB": 10**9, "TB": 10**12}
_SIZE = re.compile(r"\s*(\d+(?:\.\d+)?)\s*([KMGT]?B)\s*", re.IGNORECASE)


def parse_size(value) -> int | None:
    """A size in bytes: a positive integer, or a text such as "500 MB" or
    "1.5 GB" (decimal units); None if ``value`` is neither."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        match = _SIZE.fullmatch(value)
        if match is None:
            return None
        value = int(float(match[1]) * SIZE_UNITS[match[2].upper()])
    return value if isinstance(value, int) and value > 0 else None


def format_size(size: int) -> str:
    """A size in bytes as a short text, e.g. "1.5 GB"."""
    for unit in ("TB", "GB", "MB", "KB"):
        if size >= SIZE_UNITS[unit]:
            return f"{size / SIZE_UNITS[unit]:.3g} {unit}"
    return f"{size} B"


def _is_retention(retention) -> bool:
    if not isinstance(retention, dict) or len(retention) != 1:
        return False
    ((key, value),) = retention.items()
    if key == "keep":
        return isinstance(value, int) and not isinstance(value, bool) and value >= 1
    return key == "max_size" and parse_size(value) is not None


def retention_keep(data: dict | None) -> int | None:
    """Number of editions kept by the retention of a metadata dict, or None."""
    retention = (data or {}).get("retention")
    return retention.get("keep") if isinstance(retention, dict) else None


def retention_max_size(data: dict | None) -> int | None:
    """Size limit, in bytes, of the retention of a metadata dict, or None."""
    retention = (data or {}).get("retention")
    if not isinstance(retention, dict):
        return None
    return parse_size(retention.get("max_size"))


def is_downloadable(data: dict | None) -> bool:
    """True if the metadata has a (non-empty) download configuration."""
    download = (data or {}).get("download")
    return isinstance(download, dict) and bool(download)


def parse_reference(ref: str) -> tuple[str, Category, str]:
    """Parses a dataset reference ``theme/category/dataset``.

    Raises:
        ValueError: If the reference has not three parts or a wrong category.
    """
    parts = ref.split("/")
    if len(parts) != 3 or not all(parts):
        raise ValueError(f"'{ref}' must be theme/category/dataset")
    try:
        category = Category.parse(parts[1])
    except ValueError:
        raise ValueError(f"'{ref}': '{parts[1]}' is not Sources or Data") from None
    return parts[0], category, parts[2]
