"""A compact Markdown index of the catalog, to read in one go (by a person or
an AI agent) instead of browsing the folders."""

from .dataset import Dataset
from .metadata import MetadataError
from .names import CATALOG_FILES
from .readme import _cell, _size
from .stac import parquet_info

HEADER = """\
# Catalog summary

One section per dataset: reference (for `Catalog.dataset()`), title, layout,
size, columns of the first Parquet file and notes of `metadata.yaml`. The
README of each dataset has the full documentation.
"""


def _first_sentence(text: str, limit: int = 200) -> str:
    text = " ".join(text.split())
    end = text.find(". ")
    text = text if end == -1 else text[: end + 1]
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _count(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _type(text: str, limit: int = 40) -> str:
    """A column type, shortened (nested types can be very long)."""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _layout(dataset: Dataset) -> str:
    if dataset.is_file:
        return "single file"
    editions = dataset.editions()
    if editions:
        if len(editions) == 1:
            return f"1 edition ({editions[0]})"
        return f"{len(editions)} editions ({editions[0]} to {editions[-1]})"
    partitions = dataset.partitions()
    if partitions:
        keys = ", ".join(dataset.partition_keys())
        return f"partitioned by {keys} ({_count(len(partitions), 'partition')})"
    return "folder"


def dataset_summary(dataset: Dataset) -> list[str]:
    """The lines of one dataset in the summary."""
    try:
        meta = dataset.metadata() or {}
        invalid = False
    except MetadataError:
        meta, invalid = {}, True

    title = f" — {_cell(meta['title'])}" if meta.get("title") else ""
    lines = [f"## `{dataset.ref}`{title}", ""]
    if meta.get("description"):
        lines += [_first_sentence(meta["description"]), ""]

    files = [f for f in dataset.files() if f.name not in CATALOG_FILES]
    size = sum(f.stat().st_size for f in files)
    lines.append(
        f"- Layout: {_layout(dataset)}; {_count(len(files), 'file')}, {_size(size)}"
    )
    if invalid:
        lines.append("- metadata.yaml is invalid (see `check()`)")
    elif not meta and not dataset.is_file:
        lines.append("- No metadata.yaml")
    for ref in meta.get("derived_from") or []:
        lines.append(f"- Derived from `{ref}`")

    parquet = [f for f in files if f.suffix.lower() == ".parquet"]
    if parquet:
        try:
            columns = parquet_info(parquet[0]).columns
        except Exception:  # noqa: BLE001 - an unreadable file is reported by check()
            columns = None
        if columns is not None:
            text = ", ".join(f"{name} ({_type(kind)})" for name, kind in columns)
            lines.append(f"- Columns ({len(columns)}): {text}")
    if meta.get("notes"):
        lines.append(f"- Notes: {_cell(meta['notes'])}")
    lines.append("")
    return lines


def summary(datasets: list[Dataset]) -> str:
    """The summary of a list of datasets."""
    lines = [HEADER]
    for dataset in datasets:
        lines += dataset_summary(dataset)
    return "\n".join(lines).rstrip() + "\n"
