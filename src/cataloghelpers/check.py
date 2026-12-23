import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pyarrow.parquet as pq

from .dataset import Dataset, is_edition_name, parse_partition
from .names import Category, is_visible

DATA_SUFFIXES = frozenset({".parquet", ".tif", ".tiff"})
"""File formats allowed in Data: (Geo)Parquet, and COG for rasters (the COG
layout itself is not checked)."""

METADATA_NAMES = frozenset(
    {"metadata.yaml", "README.md", "collection.json", "catalog.json"}
)
"""Catalog files allowed anywhere, beside the data."""

VERSION_PATTERN = re.compile(r"(?:^|[\s_.-])v\d+(?:[\s_.-]|$)", re.IGNORECASE)
"""A version in a name: "resultats v7", "file_v2.csv"."""


@dataclass(frozen=True)
class Issue:
    """A problem found by ``Catalog.check()``.

    Attributes:
        theme (str): Theme, in NFC.
        category (str): ``"Sources"`` or ``"Data"``.
        path (str): Path relative to the catalog root, with ``/``.
        rule (str): Short identifier of the rule (see ``RULES``).
        message (str): Explanation.
    """

    theme: str
    category: str
    path: str
    rule: str
    message: str


RULES = {
    "loose-file": "file directly in a category folder, outside a dataset folder",
    "data-format": "format not allowed in Data (only Parquet and COG)",
    "unwanted-file": "notebook or temporary file",
    "name": "space or version number in a dataset or Data file name",
    "edition-name": "Sources edition folder not named by an ISO date",
    "partition": "Data folder that is not a consistent Hive partition",
    "empty": "dataset without files",
    "schema": "Parquet file whose schema differs from the dataset's first file",
    "unreadable": "Parquet file whose schema cannot be read",
}
"""The rules of ``Catalog.check()``."""


def _is_unwanted(name: str) -> bool:
    return name.endswith((".ipynb", ".pyc")) or name.startswith("~$")


def _name_problem(name: str) -> str | None:
    problems = []
    if " " in name:
        problems.append("a space")
    if VERSION_PATTERN.search(Path(name).stem):
        problems.append("a version number")
    return f"contains {' and '.join(problems)}" if problems else None


def _visible_files(path: Path) -> list[Path]:
    """Files under ``path``, skipping names starting with ``.`` or ``_``."""
    return sorted(
        p
        for p in path.rglob("*")
        if p.is_file() and all(is_visible(part) for part in p.relative_to(path).parts)
    )


def check_datasets(
    root: Path, theme: str, category: Category, datasets: list[Dataset]
) -> list[Issue]:
    """Checks the datasets of a category folder."""
    issues = []

    def add(p: Path, rule: str, message: str) -> None:
        relative = p.relative_to(root).as_posix()
        issues.append(Issue(theme, category.value, relative, rule, message))

    for dataset in datasets:
        p = dataset.path
        if dataset.is_file:
            if p.name in METADATA_NAMES:
                continue
            if _is_unwanted(p.name):
                add(p, "unwanted-file", f"'{p.name}' does not belong in a catalog.")
                continue
            add(p, "loose-file", "Move the file into a dataset folder.")
            files = [p]
        else:
            problem = _name_problem(p.name)
            if problem:
                add(p, "name", f"Dataset name {problem}.")
            files = _visible_files(p)
            if not files:
                add(p, "empty", "The dataset has no files.")
            if category is Category.SOURCES:
                for folder in dataset._subfolders():
                    if not is_edition_name(folder.name):
                        add(
                            folder,
                            "edition-name",
                            "Name editions by an ISO date: 2026, 2026-09 or "
                            "2026-03-15.",
                        )
            else:
                _check_partitions(dataset, add)

        for f in files:
            if f.name in METADATA_NAMES:
                continue
            if _is_unwanted(f.name):
                if f != p:
                    add(f, "unwanted-file", f"'{f.name}' does not belong here.")
                continue
            if category is Category.DATA:
                if f.suffix.lower() not in DATA_SUFFIXES:
                    add(
                        f,
                        "data-format",
                        f"'{f.suffix}' is not allowed in Data; keep it in Sources.",
                    )
                problem = _name_problem(f.name)
                if problem:
                    add(f, "name", f"File name {problem}.")

        if category is Category.DATA and not dataset.is_file:
            _check_schemas(files, add)

    return issues


def _check_partitions(dataset: Dataset, add) -> None:
    """Hive layout of a Data dataset: every folder is ``key=value``, the keys
    are the same at the same depth (the most frequent key is expected), and
    files are only in leaf folders."""
    hive: list[tuple[Path, int, str]] = []

    def walk(path: Path, depth: int) -> None:
        folders = dataset._subfolders(path)
        has_files = any(
            p.is_file() and is_visible(p.name) and p.name not in METADATA_NAMES
            for p in path.iterdir()
        )
        if folders and has_files:
            add(path, "partition", "Files beside partition folders.")
        for folder in folders:
            parsed = parse_partition(folder.name)
            if parsed is None:
                add(folder, "partition", "Folder is not a partition (key=value).")
                continue
            hive.append((folder, depth, parsed[0]))
            walk(folder, depth + 1)

    walk(dataset.path, 0)

    counts = Counter((depth, key) for _, depth, key in hive)
    expected = {}
    for (depth, key), n in sorted(counts.items()):
        if depth not in expected or n > counts[depth, expected[depth]]:
            expected[depth] = key
    for folder, depth, key in hive:
        if key != expected[depth]:
            add(
                folder,
                "partition",
                f"Partition key '{key}' where '{expected[depth]}' is expected.",
            )


def _check_schemas(files: list[Path], add) -> None:
    """All Parquet files of a dataset have the same column names and types."""
    reference = None
    for f in files:
        if f.suffix.lower() != ".parquet":
            continue
        try:
            schema = pq.read_schema(f)
        except Exception as e:  # noqa: BLE001 - any reading error is reported
            add(f, "unreadable", f"Schema cannot be read: {e}")
            continue
        columns = [(field.name, field.type) for field in schema]
        if reference is None:
            reference = (f, columns)
        elif columns != reference[1]:
            add(
                f,
                "schema",
                f"Columns differ from those of '{reference[0].name}'.",
            )
