import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import provenancehelpers as ph
import pyarrow as pa
import pyarrow.parquet as pq

from .dataset import Dataset, is_edition_name, parse_partition
from .geometry_check import check_geometries
from .metadata import (
    MetadataError,
    format_size,
    is_downloadable,
    load_metadata,
    parse_reference,
    retention_keep,
    retention_max_size,
    validate_metadata,
)
from .names import CATALOG_FILES, Category, is_visible
from .partitioning import file_problems, partitioning
from .references import REFERENCE_TYPES, Definitions, reference_problems, references
from .settings import SETTINGS_FILE, geometry_settings, load_settings
from .styles import missing_columns

DATA_SUFFIXES = frozenset({".parquet", ".tif", ".tiff"})
"""File formats allowed in Data: (Geo)Parquet, and COG for rasters (the COG
layout itself is not checked)."""

METADATA_NAMES = CATALOG_FILES
"""Catalog files allowed anywhere, beside the data."""

GEOMETRY_NAMES = frozenset({"geometry", "geom", "wkb_geometry"})
"""Names of a WKB geometry column, checked for GeoParquet metadata."""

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
    "manifest": "invalid manifest, or two snapshots with the same number",
    "schema-change": "columns removed or retyped since the last snapshot",
    "provenance": "Parquet file with an invalid or older provenance block",
    "geoparquet": "Parquet file with a WKB geometry column but no GeoParquet metadata",
    "metadata-missing": "dataset folder without metadata.yaml",
    "metadata": "invalid metadata.yaml, or a reference to a missing dataset or file",
    "retention": "retention in a Data dataset, without a download configuration, "
    "or max_size with editions",
    "purgeable": "Sources editions or files beyond the retention, to delete with "
    "purge()",
    "partitioning": "declared partitioning absent from the folders or not matching "
    "the values of the files",
    "columns": "documented column absent from the files, or columns without "
    "documentation in a partly documented dataset",
    "references": "column of identifiers of an unknown type, not checked by a "
    "snapshot, or whose values are not those declared",
    "styles": "declared QGIS style without file, or using a column absent from the "
    "files",
    "settings": "invalid catalog.yaml",
    "crs": "geometries of a Data dataset in another CRS than the expected one",
    "precision": "coordinates of a Data dataset finer than the expected precision",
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


def read_settings(root: Path) -> tuple[dict, list[Issue]]:
    """The settings of the catalog, and the problems of ``catalog.yaml``: empty
    settings when it is invalid."""
    try:
        return load_settings(root), []
    except MetadataError as e:
        return {}, [
            Issue("", "", SETTINGS_FILE, "settings", p[0].upper() + p[1:] + ".")
            for p in e.problems
        ]


def check_datasets(
    root: Path,
    theme: str,
    category: Category,
    datasets: list[Dataset],
    settings: dict,
) -> list[Issue]:
    """Checks the datasets of a category folder."""
    issues = []
    definitions = Definitions(root)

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
            data = _check_metadata(root, dataset, add)
            _check_snapshots(dataset, add)
            _check_styles(dataset, data, files, add)
            _check_references(dataset, files, definitions, add)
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
                _check_partitioning(dataset, data, files, add)
                _check_columns(dataset, data, files, add)
                check_geometries(files, geometry_settings(settings, data), add)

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
        if b"geo" not in (schema.metadata or {}) and any(
            field.name in GEOMETRY_NAMES
            and (pa.types.is_binary(field.type) or pa.types.is_large_binary(field.type))
            for field in schema
        ):
            add(
                f,
                "geoparquet",
                "No GeoParquet metadata (CRS, bbox): write it with geopandas.",
            )
        block = ph.from_metadata(schema.metadata)
        if block is not None:
            problems = ph.validate(block)
            if problems:
                add(
                    f,
                    "provenance",
                    "Provenance block not valid (older format?): "
                    + "; ".join(problems[:3])
                    + ".",
                )
        columns = [(field.name, field.type) for field in schema]
        if reference is None:
            reference = (f, columns)
        elif columns != reference[1]:
            add(
                f,
                "schema",
                f"Columns differ from those of '{reference[0].name}'.",
            )


def _check_partitioning(
    dataset: Dataset, data: dict | None, files: list[Path], add
) -> None:
    """The declared partition keys are partition folders, and the min/max of
    their columns in each Parquet file give the values of its folders."""
    from .dataset import _partition_values

    spec = partitioning(data)
    if not spec or not files:
        return
    keys = dataset.partition_keys()
    missing = [k for k in spec if k not in keys]
    for key in missing:
        add(
            dataset.metadata_path,
            "partitioning",
            f"Declared partition '{key}' is not a partition folder.",
        )
    spec = {k: v for k, v in spec.items() if k not in missing}
    if not spec:
        return
    for f in files:
        if f.suffix.lower() != ".parquet":
            continue
        values = _partition_values(f.relative_to(dataset.path))
        try:
            problems = file_problems(f, values, spec)
        except Exception:  # noqa: BLE001 - unreadable files are reported elsewhere
            continue
        for problem in problems:
            add(f, "partitioning", problem)


def _check_columns(dataset: Dataset, data: dict | None, files: list[Path], add):
    """The columns of ``metadata.yaml`` are in the files, and a dataset with
    documented columns documents all of them (first Parquet file)."""
    from .columns import merge_columns
    from .stac import parquet_info

    parquet = [f for f in files if f.suffix.lower() == ".parquet"]
    if not parquet:
        return
    try:
        info = parquet_info(min(parquet))
    except Exception:  # noqa: BLE001 - unreadable files are reported elsewhere
        return
    names = [name for name, _ in info.columns]
    declared = (data or {}).get("columns") or {}
    for name in declared:
        if name not in names:
            add(
                dataset.metadata_path,
                "columns",
                f"Documented column '{name}' is not in the files.",
            )
    documented = merge_columns(names, info.documented, declared)
    missing = [name for name in names if name not in documented]
    if missing and len(missing) < len(names):
        add(
            dataset.path,
            "columns",
            f"Columns without documentation: {', '.join(missing)}.",
        )


def _check_references(
    dataset: Dataset, files: list[Path], definitions: Definitions, add
) -> None:
    """The types of the columns of identifiers are known, and the last snapshot has
    checked their values: they are not read again here."""
    if not any(f.suffix.lower() == ".parquet" for f in files):
        return
    try:
        names = {n for n, _ in dataset.schema() or []}
        declared = references(dataset.columns())
        latest = dataset.latest_snapshot()
    except Exception:  # noqa: BLE001 - invalid files are reported elsewhere
        return
    checked = {r["column"]: r for r in latest.references} if latest else {}
    unchecked = []
    for name, reference in declared.items():
        if name not in names:
            continue
        type_ = reference.type
        if type_ not in REFERENCE_TYPES and type_ not in definitions:
            add(
                dataset.path,
                "references",
                f"'{name}': unknown type '{type_}', defined by no dataset.",
            )
        entry = checked.get(name, {})
        now = (type_, reference.defines, reference.edition)
        if now != (entry.get("type"), entry.get("defines"), entry.get("edition")):
            unchecked.append(name)
            continue
        for problem in reference_problems(entry):
            add(dataset.path, "references", f"{problem}.")
    if unchecked:
        add(
            dataset.path,
            "references",
            f"Identifiers not checked: {', '.join(unchecked)}; use write_snapshot().",
        )


def _check_styles(dataset: Dataset, data: dict | None, files: list[Path], add):
    """The styles of ``metadata.yaml`` exist, and the columns that they use are
    in the first Parquet file."""
    from .stac import parquet_info

    if not (data or {}).get("styles"):
        return
    parquet = [f for f in files if f.suffix.lower() == ".parquet"]
    try:
        names = [n for n, _ in parquet_info(min(parquet)).columns] if parquet else None
    except Exception:  # noqa: BLE001 - unreadable files are reported elsewhere
        names = None
    for name, style in dataset.styles().items():
        path = style["path"]
        if not path.is_file():
            add(dataset.metadata_path, "styles", f"Style '{name}' has no file.")
            continue
        try:
            missing = missing_columns(path, names) if names is not None else []
        except ValueError as e:
            add(path, "styles", str(e) + ".")
            continue
        if missing:
            add(
                path,
                "styles",
                f"Style '{name}' uses columns absent from the files: "
                f"{', '.join(missing)}.",
            )


def _check_metadata(root: Path, dataset: Dataset, add) -> dict | None:
    """``metadata.yaml`` exists, is valid, and its references exist; returns
    the metadata when it is valid."""
    path = dataset.metadata_path
    if not path.is_file():
        add(dataset.path, "metadata-missing", "Add a metadata.yaml.")
        return None
    try:
        data = load_metadata(path)
    except MetadataError as e:
        for problem in e.problems:
            add(path, "metadata", problem.capitalize() + ".")
        return None
    problems = validate_metadata(data)
    for problem in problems:
        add(path, "metadata", problem[0].upper() + problem[1:] + ".")
    keep, max_size = retention_keep(data), retention_max_size(data)
    if (keep is not None or max_size is not None) and not problems:
        if dataset.category is not Category.SOURCES:
            add(path, "retention", "Retention applies to Sources only.")
        elif not is_downloadable(data):
            add(
                path,
                "retention",
                "Retention needs a download configuration: purge() refuses "
                "this dataset.",
            )
        elif max_size is not None and dataset.editions():
            add(path, "retention", "max_size applies to a dataset without editions.")
        elif max_size is not None:
            if files := dataset.purgeable():
                size = format_size(sum(f.stat().st_size for f in files))
                add(
                    dataset.path,
                    "purgeable",
                    f"{len(files)} file(s), {size}, beyond max_size "
                    f"({format_size(max_size)}): delete with purge().",
                )
        else:
            for folder in dataset.purgeable():
                add(
                    folder,
                    "purgeable",
                    f"Edition beyond the retention (keep: {keep}): delete it "
                    "with purge().",
                )

    if "partitioning" in data and not problems:
        if dataset.category is not Category.DATA:
            add(path, "partitioning", "Partitioning applies to Data datasets only.")

    for name in data.get("documentation") or []:
        if isinstance(name, str) and not (dataset.path / name).is_file():
            add(path, "metadata", f"Documentation '{name}' does not exist.")
    for ref in data.get("derived_from") or []:
        try:
            theme, category, name = parse_reference(ref)
        except (ValueError, AttributeError):
            continue  # already reported by validate_metadata
        if not _dataset_exists(root, theme, category, name):
            add(path, "metadata", f"Dataset '{ref}' of derived_from does not exist.")
    return None if problems else data


def _dataset_exists(root: Path, theme: str, category: Category, name: str) -> bool:
    from .names import _find_dir, _find_entry

    try:
        theme_path = _find_dir(root, theme)
        cat_path = theme_path and _find_dir(theme_path, category.value)
        return bool(cat_path and _find_entry(cat_path, name, hidden="._"))
    except ValueError:
        return False


def _check_snapshots(dataset: Dataset, add) -> None:
    """Manifests are readable, their numbers unique, and the schema has not
    lost or retyped columns since the last snapshot."""
    from .manifest import manifest_files, read_snapshot, schema_changes

    paths = manifest_files(dataset.path)
    if not paths:
        return
    snapshots = []
    for p in paths:
        try:
            snapshots.append(read_snapshot(p))
        except ValueError as e:
            add(p, "manifest", str(e))
    numbers = Counter(s.number for s in snapshots)
    for s in snapshots:
        if numbers[s.number] > 1:
            add(
                s.path,
                "manifest",
                f"Snapshot {s.number} written twice (at the same time?).",
            )
    if not snapshots:
        return
    latest = max(snapshots, key=lambda s: (s.number, s.created))
    try:
        changes = schema_changes(latest.schema, dataset.schema())
    except Exception:  # noqa: BLE001 - unreadable files are reported elsewhere
        return
    lost = changes["removed"] + changes["changed"]
    if lost:
        add(
            dataset.path,
            "schema-change",
            f"Since snapshot {latest.number}: " + ", ".join(lost) + ".",
        )
