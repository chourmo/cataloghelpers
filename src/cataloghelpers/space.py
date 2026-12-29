"""Space used by the datasets, and where some of it could be saved."""

import unicodedata
from pathlib import Path

import pyarrow.parquet as pq

from .check import DATA_SUFFIXES
from .dataset import Dataset
from .metadata import (
    MetadataError,
    is_downloadable,
    load_metadata,
    parse_reference,
    retention_keep,
    retention_max_size,
)
from .names import CATALOG_FILES, Category, is_visible

SAVINGS_COLUMNS = (
    "theme",
    "category",
    "dataset",
    "size",
    "old_editions",
    "purgeable",
    "downloadable",
    "used_by",
    "not_parquet",
    "not_zstd",
    "possible",
)
"""Columns of ``Catalog.savings()``."""


def _key(theme: str, category: Category, name: str) -> tuple[str, str, str]:
    def norm(text: str) -> str:
        return unicodedata.normalize("NFC", text).casefold()

    return norm(theme), category.value, norm(name)


def _size(paths) -> int:
    return sum(p.stat().st_size for p in paths if p.is_file())


def _all_files(path: Path) -> list[Path]:
    return [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]


def _metadata(dataset: Dataset) -> dict | None:
    """metadata.yaml as read, None if missing or unreadable (see check())."""
    if dataset.is_file or not dataset.metadata_path.is_file():
        return None
    try:
        return load_metadata(dataset.metadata_path)
    except MetadataError:
        return None


def _is_zstd(path: Path) -> bool | None:
    """True if every column chunk is ZSTD compressed; None if unreadable."""
    try:
        meta = pq.ParquetFile(path).metadata
    except Exception:  # noqa: BLE001 - unreadable files are reported by check()
        return None
    return all(
        meta.row_group(i).column(j).compression == "ZSTD"
        for i in range(meta.num_row_groups)
        for j in range(meta.num_columns)
    )


def users(datasets: list[Dataset]) -> dict[tuple, list[str]]:
    """For each dataset key, the datasets whose ``derived_from`` lists it."""
    used: dict[tuple, list[str]] = {}
    for d in datasets:
        for ref in (_metadata(d) or {}).get("derived_from") or []:
            try:
                theme, category, name = parse_reference(ref)
            except (ValueError, AttributeError):
                continue
            used.setdefault(_key(theme, category, name), []).append(
                f"{d.theme}/{d.category.value}/{d.name}"
            )
    return used


def savings_row(dataset: Dataset, used_by: list[str]) -> dict:
    """The row of ``Catalog.savings()`` for one dataset."""
    data = _metadata(dataset)
    row = {
        "theme": dataset.theme,
        "category": dataset.category.value,
        "dataset": dataset.name,
        "size": _size(_all_files(dataset.path)),
        "old_editions": 0,
        "purgeable": 0,
        "downloadable": is_downloadable(data),
        "used_by": sorted(used_by),
        "not_parquet": 0,
        "not_zstd": 0,
    }
    if dataset.category is Category.SOURCES and not dataset.is_file:
        keep = retention_keep(data)
        editions = dataset.editions()
        old = editions[: max(len(editions) - (keep or 1), 0)]
        row["old_editions"] = sum(_size(_all_files(dataset.path / e)) for e in old)
        if keep is not None and row["downloadable"]:
            row["purgeable"] = row["old_editions"]
        elif retention_max_size(data) is not None and row["downloadable"]:
            try:
                row["purgeable"] = _size(dataset.purgeable())
            except MetadataError:  # reported by check()
                pass
    elif dataset.category is Category.DATA:
        base = dataset.path
        for f in _all_files(base):
            relative = f.relative_to(base.parent)
            if not all(is_visible(part) for part in relative.parts):
                continue
            if f.name in CATALOG_FILES:
                continue
            if f.suffix.lower() not in DATA_SUFFIXES:
                row["not_parquet"] += f.stat().st_size
            elif f.suffix.lower() == ".parquet" and _is_zstd(f) is False:
                row["not_zstd"] += f.stat().st_size
    # purgeable is a part of old_editions with keep, without editions otherwise
    unused = max(row["old_editions"], row["purgeable"])
    row["possible"] = unused + row["not_parquet"] + row["not_zstd"]
    return row
