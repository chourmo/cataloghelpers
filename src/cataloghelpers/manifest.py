"""Snapshots of a dataset: append-only manifests, as in Iceberg.

A snapshot lists the files of a dataset at a time: path, size, date of last
change, and for Parquet files the row count, the GeoParquet version and bbox.
It is written by an explicit call, ``Dataset.write_snapshot()``, after the files
are written, in ``<dataset>/_manifest/<number>-<id>.json``. Manifests are never
modified: the current snapshot is the one with the highest number, a tag
designates the last snapshot that carries it. Unique file names keep two
snapshots written at the same time by two people (on a shared drive), both
reported by ``Catalog.check()``.
"""

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

MANIFEST_FOLDER = "_manifest"
MANIFEST_VERSION = 1
MANIFEST_NAME = re.compile(r"^(?P<number>\d{6})-[0-9a-f]{8}\.json$")
TAG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
RESERVED_TAGS = frozenset({"latest"})


class SchemaChangeError(ValueError):
    """Columns removed or retyped since the last snapshot."""

    def __init__(self, changes: dict):
        self.changes = changes
        parts = [
            f"{key}: {', '.join(values)}"
            for key, values in changes.items()
            if values and key != "added"
        ]
        super().__init__(
            "The schema changed since the last snapshot ("
            + "; ".join(parts)
            + "); use allow_schema_change=True to accept it."
        )


@dataclass(frozen=True)
class Snapshot:
    """A manifest of a dataset, as read from its file.

    Attributes:
        path (Path): The manifest file, in the ``_manifest`` folder.
        number (int): Number of the snapshot, from 1.
        created (str): Creation time, ISO 8601.
        tags (list[str]): Tags given to ``Dataset.write_snapshot()``.
        schema_version (int or None): Incremented when the columns change;
            None without Parquet file.
        schema (list or None): Columns ``[name, type]`` of the first Parquet
            file.
        files (list[dict]): One entry per file: ``path`` (relative), ``size``
            and ``modified``; ``rows``, ``bbox`` and ``geoparquet_version``
            for Parquet files; ``sha256`` with a checksum; ``edition`` or
            ``partition`` when they apply.
        data (dict): The whole manifest.
    """

    path: Path
    number: int
    created: str
    tags: list[str]
    schema_version: int | None
    schema: list[list[str]] | None
    files: list[dict]
    data: dict = field(repr=False)

    @property
    def size(self) -> int:
        """Total size of the files, in bytes."""
        return sum(f["size"] for f in self.files)

    @property
    def references(self) -> list[dict]:
        """The check of the columns of identifiers, one dict per column.

        ``column``, ``type``, ``defines``, ``edition``, the number of distinct
        ``values``, ``invalid`` and ``unknown`` ones with some examples, and the
        ``datasets`` where they were looked for.
        """
        return self.data.get("references", [])

    @property
    def rows(self) -> int | None:
        """Total row count of the Parquet files, None if there is none."""
        rows = [f["rows"] for f in self.files if "rows" in f]
        return sum(rows) if rows else None


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, UTC).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    """SHA-256 of a file, read by blocks."""
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_snapshot(path: Path) -> Snapshot:
    """Reads a manifest file.

    Raises:
        ValueError: If the file is not a valid manifest.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("manifest_version") != MANIFEST_VERSION:
            raise ValueError("unknown manifest_version")
        return Snapshot(
            path=path,
            number=int(data["snapshot"]),
            created=data["created"],
            tags=list(data.get("tags", [])),
            schema_version=data.get("schema_version"),
            schema=data.get("schema"),
            files=list(data["files"]),
            data=data,
        )
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ValueError(f"Invalid manifest '{path.name}': {e}") from None


def manifest_files(dataset_path: Path) -> list[Path]:
    """The manifest files of a dataset, by name."""
    folder = dataset_path / MANIFEST_FOLDER
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if MANIFEST_NAME.match(p.name))


def schema_changes(
    previous: list[list[str]] | None, current: list[list[str]] | None
) -> dict[str, list[str]]:
    """Columns added, removed, or whose type changed (``changed``)."""
    before = dict(map(tuple, previous or []))
    after = dict(map(tuple, current or []))
    return {
        "added": [c for c in after if c not in before],
        "removed": [c for c in before if c not in after],
        "changed": [
            f"{c} ({before[c]} → {after[c]})"
            for c in after
            if c in before and before[c] != after[c]
        ],
    }


def check_tags(tags) -> list[str]:
    """Validates tags; returns them as a list.

    Raises:
        ValueError: If a tag is reserved or not made of letters, digits,
            ``.``, ``_`` and ``-``.
    """
    tags = [tags] if isinstance(tags, str) else list(tags)
    for tag in tags:
        if not isinstance(tag, str) or not TAG_PATTERN.match(tag):
            raise ValueError(f"Invalid tag '{tag}': letters, digits, '.', '_', '-'.")
        if tag in RESERVED_TAGS:
            raise ValueError(f"'{tag}' is implicit: the last snapshot.")
    return tags


def new_manifest_path(dataset_path: Path, number: int) -> Path:
    """A unique manifest name: ``<number>-<random id>.json``."""
    return dataset_path / MANIFEST_FOLDER / f"{number:06d}-{uuid.uuid4().hex[:8]}.json"


def describe_file(path: Path, relative: str, checksum: bool, info) -> dict:
    """The entry of a file in a manifest."""
    stat = path.stat()
    entry = {"path": relative, "size": stat.st_size, "modified": _iso(stat.st_mtime)}
    if info is not None:
        entry["rows"] = info.row_count
        if info.geoparquet_version:
            entry["geoparquet_version"] = info.geoparquet_version
        if info.bbox is not None:
            entry["bbox"] = info.bbox
    if checksum:
        entry["sha256"] = sha256(path)
    return entry
