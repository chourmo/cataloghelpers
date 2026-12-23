"""Declared partitioning of a Data dataset: partition keys computed from a column.

The ``partitioning`` key of ``metadata.yaml`` maps a Hive partition key to the
column it is computed from and a transform, as Iceberg's partition specs:

    partitioning:
      year: {column: journey_start_datetime, transform: year}

The folders stay the only truth: the declaration documents how they are made,
and ``Catalog.check()`` compares it to the files, reading only the min/max
statistics of the Parquet footers. Keys not computed from a column (``edition``,
``zone``) are not declared.
"""

import datetime as dt
import re
from pathlib import Path

import pyarrow.parquet as pq

TRANSFORMS = ("identity", "year", "month", "day")
"""Transforms of a partition value: ``identity`` keeps the value; ``year``,
``month`` and ``day`` give ``2026``, ``2026-03`` and ``2026-03-15`` from a date,
a timestamp (in UTC when it has a time zone, as Iceberg) or an ISO text."""

_LENGTHS = {"year": 4, "month": 7, "day": 10}
_ISO = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?")


def validate_partitioning(value) -> list[str]:
    """Returns the problems of a ``partitioning`` metadata value."""
    from .dataset import PARTITION_KEY_PATTERN

    message = (
        "'partitioning' must map partition keys to {column: name, "
        f"transform: {'|'.join(TRANSFORMS)}}}"
    )
    if not isinstance(value, dict) or not value:
        return [message]
    problems = []
    for key, spec in value.items():
        if not isinstance(key, str) or not PARTITION_KEY_PATTERN.match(key):
            problems.append(f"'partitioning': '{key}' is not a partition key")
            continue
        if (
            not isinstance(spec, dict)
            or not set(spec) <= {"column", "transform"}
            or not isinstance(spec.get("column"), str)
            or not spec["column"]
        ):
            problems.append(f"{message} ('{key}')")
            continue
        if spec.get("transform", "identity") not in TRANSFORMS:
            problems.append(
                f"'partitioning' '{key}': transform must be one of "
                f"{', '.join(TRANSFORMS)}"
            )
    return problems


def partitioning(data: dict | None) -> dict[str, tuple[str, str]]:
    """Returns ``{key: (column, transform)}`` from a valid metadata dict."""
    value = (data or {}).get("partitioning")
    if not isinstance(value, dict):
        return {}
    return {
        key: (spec["column"], spec.get("transform", "identity"))
        for key, spec in value.items()
    }


def transform(value, name: str) -> str | None:
    """Partition value (as in a folder name) of a column value, or None if the
    transform does not apply to it."""
    if name == "identity":
        return str(value).lower() if isinstance(value, bool) else str(value)
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None:
            value = value.astimezone(dt.UTC)
        text = value.date().isoformat()
    elif isinstance(value, dt.date):
        text = value.isoformat()
    elif isinstance(value, str):
        match = _ISO.match(value)
        if match is None or len(match.group()) < _LENGTHS[name]:
            return None
        text = match.group()
    else:
        return None
    return text[: _LENGTHS[name]]


def file_problems(
    path: Path, values: dict[str, str], spec: dict[str, tuple[str, str]]
) -> list[str]:
    """Compares the partition values of a Parquet file (from its folders) with
    the min/max statistics of the declared columns.

    A column missing from the file is accepted for ``identity`` (the value is
    then only in the folder name, as pyarrow writes it). Row groups without
    statistics are not checked.
    """
    metadata = pq.ParquetFile(path).metadata
    columns = {metadata.schema.column(j).path: j for j in range(metadata.num_columns)}
    problems = []
    for key, (column, name) in spec.items():
        if key not in values:
            continue
        expected = values[key]
        if column not in columns:
            if name != "identity":
                problems.append(f"Column '{column}' of partition '{key}' is missing.")
            continue
        low = high = None
        for i in range(metadata.num_row_groups):
            stats = metadata.row_group(i).column(columns[column]).statistics
            if stats is None or not stats.has_min_max:
                continue
            low = stats.min if low is None else min(low, stats.min)
            high = stats.max if high is None else max(high, stats.max)
        if low is None:
            continue
        found = {transform(low, name), transform(high, name)}
        if None in found:
            problems.append(
                f"Transform '{name}' does not apply to column '{column}' "
                f"({type(low).__name__} values)."
            )
        elif found != {expected}:
            problems.append(
                f"Values of '{column}' ({low} to {high}) are not all in "
                f"{key}={expected}."
            )
    return problems
