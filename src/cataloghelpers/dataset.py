import json
import os
import re
import shutil
import unicodedata
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import TYPE_CHECKING

import provenancehelpers as ph

from .archive import compact_files, compact_groups, unzipped
from .metadata import (
    METADATA_FILE,
    TEMPLATE,
    MetadataError,
    is_downloadable,
    load_metadata,
    retention_keep,
    retention_max_size,
    validate_metadata,
)
from .names import (
    CATALOG_FILES,
    Category,
    NotFoundError,
    _name_key,
    _relative_parts,
    is_visible,
)
from .settings import GeometrySettings, geometry_settings, load_settings

PARTIAL_SUFFIXES = frozenset({".part", ".raw", ".tmp"})
"""Suffixes of unfinished downloads, never purged."""

if TYPE_CHECKING:
    from .check import Issue
    from .manifest import Snapshot
    from .view import View, Zone

EDITION_PATTERN = re.compile(r"^\d{4}(-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?)?$")
"""Edition folder names: an ISO date, ``2026``, ``2026-09`` or ``2026-03-15``."""

PARTITION_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
"""Partition keys: identifiers, in English by convention (``year``, ``week``)."""


def is_edition_name(name: str) -> bool:
    """True if ``name`` is a valid edition folder name (an ISO date)."""
    return EDITION_PATTERN.match(name) is not None


def parse_partition(name: str) -> tuple[str, str] | None:
    """Returns ``(key, value)`` for a Hive folder name ``key=value``, else None."""
    key, sep, value = name.partition("=")
    if sep and value and PARTITION_KEY_PATTERN.match(key):
        return key, value
    return None


def _partition_values(relative: PurePath) -> dict[str, str]:
    """Partition values of the Hive folders in a relative path."""
    values = {}
    for part in relative.parts[:-1]:
        parsed = parse_partition(part)
        if parsed is not None:
            values[parsed[0]] = parsed[1]
    return values


@dataclass(frozen=True)
class Dataset:
    """A dataset of a catalog: a folder, or a single file.

    Layout of a folder dataset:

    - Sources: ``<dataset>/<edition>/<files>``, editions named by an ISO date
      (``2026``, ``2026-09``, ``2026-03-15``), or files directly in the folder;
    - Data: ``<dataset>/<files>``, or a Hive-partitioned dataset
      ``<dataset>/<key>=<value>/…/<files>`` (keys in English, as ``year``).

    Files and folders starting with ``.`` or ``_`` are ignored, as by pyarrow.
    A single file directly in a category folder is a dataset of one file.

    Datasets are returned by ``Catalog.dataset()``, ``Catalog.datasets()`` and
    ``Catalog.create_dataset()``.

    Attributes:
        theme (str): Theme, in NFC.
        category (Category): Sources or Data.
        path (Path): The dataset folder, or its single file.
    """

    theme: str
    category: Category
    path: Path

    @property
    def name(self) -> str:
        """Name of the dataset folder or file, in NFC."""
        return unicodedata.normalize("NFC", self.path.name)

    @property
    def is_file(self) -> bool:
        """True for a dataset of a single file."""
        return self.path.is_file()

    @property
    def ref(self) -> str:
        """Reference of the dataset, ``theme/category/name``, as accepted by
        ``Catalog.dataset()`` and the ``derived_from`` key of ``metadata.yaml``."""
        return f"{self.theme}/{self.category.value}/{self.name}"

    def __repr__(self) -> str:
        return (
            f"Dataset(theme={self.theme!r}, category={self.category.value!r}, "
            f"name={self.name!r})"
        )

    def _subfolders(self, path: Path | None = None) -> list[Path]:
        path = self.path if path is None else path
        if not path.is_dir():
            return []
        return sorted(p for p in path.iterdir() if p.is_dir() and is_visible(p.name))

    # --- editions -------------------------------------------------------

    def editions(self) -> list[str]:
        """Returns the sorted names of the edition folders (ISO dates)."""
        return sorted(p.name for p in self._subfolders() if is_edition_name(p.name))

    def latest_edition(self) -> str:
        """Returns the most recent edition.

        Raises:
            NotFoundError: If the dataset has no edition.
        """
        editions = self.editions()
        if not editions:
            raise NotFoundError(f"{self!r} has no edition.")
        return editions[-1]

    def edition_path(self, edition: str | None = None) -> Path:
        """Returns the folder of an edition, the latest one by default.

        Raises:
            NotFoundError: If the edition doesn't exist, or ``edition`` is
                None and the dataset has no edition.
        """
        edition = self.latest_edition() if edition is None else edition
        if edition not in self.editions():
            raise NotFoundError(f"Edition '{edition}' does not exist in {self!r}.")
        return self.path / edition

    def new_edition(self, edition: str) -> Path:
        """Creates the folder of a new edition and returns its path.

        Raises:
            ValueError: If ``edition`` is not an ISO date (``2026``, ``2026-09``,
                ``2026-03-15``) or if the dataset is a single file.
            FileExistsError: If the edition already exists.
        """
        if self.is_file:
            raise ValueError(f"{self!r} is a single file.")
        if not is_edition_name(edition):
            raise ValueError(
                f"Edition '{edition}' must be an ISO date: 2026, 2026-09 or 2026-03-15."
            )
        path = self.path / edition
        if path.exists():
            raise FileExistsError(f"Edition '{edition}' already exists in {self!r}.")
        path.mkdir(parents=True)
        return path

    # --- partitions -----------------------------------------------------

    def partitions(self) -> list[dict[str, str]]:
        """Returns the values of each leaf partition, sorted.

        A leaf partition is a Hive folder (``key=value``) without Hive
        sub-folders. Values are strings, as in the folder names.
        """
        leaves = []

        def walk(path: Path, values: dict[str, str]) -> None:
            children = [(p, parse_partition(p.name)) for p in self._subfolders(path)]
            hive = [(p, kv) for p, kv in children if kv is not None]
            if not hive:
                if values:
                    leaves.append(values)
                return
            for p, (key, value) in hive:
                walk(p, {**values, key: value})

        walk(self.path, {})
        return sorted(leaves, key=lambda d: tuple(d.items()))

    def partition_keys(self) -> list[str]:
        """Returns the partition keys, in folder order (empty if none)."""
        partitions = self.partitions()
        return list(partitions[0]) if partitions else []

    def partition_path(self, **values) -> Path:
        """Returns the folder of a partition, created if missing.

        ``dataset.partition_path(year=2026, week=3)`` →
        ``<dataset>/year=2026/week=3``. The keys must be those of the existing
        partitions, in the same order.

        Raises:
            ValueError: If no value is given, a key or a value is invalid, or the
                keys differ from those of the existing partitions.
        """
        if self.is_file:
            raise ValueError(f"{self!r} is a single file.")
        if not values:
            raise ValueError("Give at least one partition value.")
        parts = []
        for key, value in values.items():
            value = str(value)
            if not PARTITION_KEY_PATTERN.match(key):
                raise ValueError(f"Invalid partition key '{key}'.")
            if (
                not value
                or not is_visible(value)
                or any(c in value for c in "/\\")
                or value == ".."
            ):
                raise ValueError(f"Invalid value '{value}' for partition '{key}'.")
            parts.append(f"{key}={value}")
        existing = self.partition_keys()
        if existing and list(values) != existing:
            raise ValueError(
                f"Partition keys must be {existing} in this order, not {list(values)}."
            )
        path = self.path.joinpath(*parts)
        path.mkdir(parents=True, exist_ok=True)
        return path

    # --- files ----------------------------------------------------------

    def files(
        self,
        pattern: str = "*",
        *,
        edition: str | None = None,
        where: dict | None = None,
    ) -> list[Path]:
        """Returns the sorted files of the dataset matching ``pattern``.

        Args:
            pattern (str): A glob pattern on the file names.
            edition (str): Only the files of this edition folder (see
                ``editions()``).
            where (dict): Partition values, ``{"year": 2026}``: only the files
                whose partition folders have these values (compared as
                strings). A partition key may be named ``edition``.

        Raises:
            ValueError: If a key of ``where`` is not a partition key.
            NotFoundError: If the edition doesn't exist.
        """
        where = where or {}
        if self.is_file:
            if edition is not None or where:
                raise ValueError(f"{self!r} is a single file.")
            return [self.path] if PurePath(self.path.name).match(pattern) else []

        unknown = set(where) - set(self.partition_keys())
        if unknown:
            raise ValueError(f"Unknown partition keys: {sorted(unknown)}.")
        base = self.path if edition is None else self.edition_path(edition)
        wanted = {k: str(v) for k, v in where.items()}

        result = []
        for p in base.rglob(pattern):
            relative = p.relative_to(self.path)
            if not all(is_visible(part) for part in relative.parts):
                continue
            if not p.is_file():
                continue
            if wanted:
                values = _partition_values(relative)
                if any(values.get(k) != v for k, v in wanted.items()):
                    continue
            result.append(p)
        return sorted(result)

    def unzipped(
        self,
        pattern: str = "*",
        *,
        edition: str | None = None,
        folder: str | os.PathLike | None = None,
    ) -> AbstractContextManager[list[Path]]:
        """The files matching ``pattern``, zipped or not, to read in a ``with``.

        ``with dataset.unzipped("*.csv", edition="2026-10") as files:``. The code
        that reads a source is the same before and after ``compact()``, and for a
        source downloaded as an archive. The files inside zip archives are
        extracted to a temporary folder, deleted at the end of the block; the
        others are those of the catalog: read them, never write them.

        Args:
            pattern (str): A glob pattern on the names, in the archives too. The
                other files of a shapefile come with its ``.shp``. An archive is
                returned as it is, not opened, only if the pattern ends with
                ``.zip``.
            edition (str): Only the files of this edition folder.
            folder (path-like): Where to create the temporary folder, by default
                that of the system; it needs room for the extracted files.

        Raises:
            NotFoundError: If the edition doesn't exist.
            zipfile.BadZipFile: If an archive is damaged.
        """
        root = self.path.parent if self.is_file else self.path
        return unzipped(root, self.files(edition=edition), pattern, folder)

    def select(
        self,
        columns: list[str] | None = None,
        *,
        edition: str | None = None,
        where: dict | None = None,
        zone: "Zone | None" = None,
        clip: bool = False,
        explode: str | None = None,
    ) -> "View":
        """A view of a Data dataset: the part to read or to export.

        ``roads.select(["name", "width"], zone=zone)``. Only the schemas of the
        Parquet files are read, to check the arguments; ``view.read()`` or
        ``Catalog.export_geopackage()`` reads the rows. For other conditions or
        joins, use DuckDB or geopandas. None never filters, except for
        ``edition``.

        Args:
            columns (list): Columns, in this order; all by default. The geometry
                is always kept.
            edition (str): Value of the ``edition`` partition; the most recent
                one by default, so that editions are never mixed.
            where (dict): Other partition values, as in ``files()``; a value of
                None is ignored.
            zone (Zone): Only this area, see ``Catalog.zone()``: the objects
                touching it, or, for a table without geometry, the rows whose
                columns of area codes (``reference`` in their documentation) are
                in it. Needs shapely and pyproj, as a dataset with a geometry.
            clip (bool): Cuts the geometries at the edge of the zone. By default
                they are kept whole: positions along a line (linear referencing)
                would be wrong on a cut line.
            explode (str): A nested column (list of structs): one row per element,
                whose fields, geometry included, replace the columns of the same
                name, kept as ``parent_<name>``. A row without element stays as
                it is: ``communes.select(explode="arrondissements")`` has the
                arrondissements of Paris, Lyon and Marseille, and the other
                communes.

        Raises:
            ValueError: If the dataset is not in Data or has no Parquet file, a
                column or a partition doesn't exist, the files have different
                columns, or the table cannot be limited to the zone.
        """
        from .view import select

        return select(
            self,
            columns,
            edition=edition,
            where=where,
            zone=zone,
            clip=clip,
            explode=explode,
        )

    def write_path(self, filename: str | PurePath, *, overwrite: bool = False) -> Path:
        """Returns the path where to write a file of the dataset.

        The file itself is not created: the caller writes it, with any library.
        ``filename`` is relative to the dataset folder and may contain
        sub-folders (``"year=2026/part-0.parquet"``, ``"2026-03/file.zip"``),
        which are created.

        Raises:
            ValueError: If the dataset is a single file, or ``filename`` points
                outside the dataset.
            FileExistsError: If the file exists and ``overwrite`` is False.
            IsADirectoryError: If the path is an existing folder.
        """
        if self.is_file:
            raise ValueError(f"{self!r} is a single file.")
        dest = self.path.joinpath(*_relative_parts(filename))
        if dest.is_dir():
            raise IsADirectoryError(f"'{filename}' is a folder.")
        if dest.exists() and not overwrite:
            raise FileExistsError(
                f"'{filename}' already exists in {self!r} (use overwrite=True)."
            )
        dest.parent.mkdir(parents=True, exist_ok=True)
        return dest

    def add_file(
        self,
        src: str | os.PathLike,
        *,
        edition: str | None = None,
        overwrite: bool = False,
    ) -> Path:
        """Copies a file into the dataset, or into one of its editions.

        Args:
            src (str or path-like): The file to copy; its name is kept.
            edition (str): The edition folder (an ISO date), created if missing.
            overwrite (bool): Replaces an existing file of the same name.

        Returns:
            The path of the copy.

        Raises:
            FileNotFoundError: If ``src`` is not a file.
            ValueError: If the dataset is a single file, or ``edition`` is not
                an ISO date.
            FileExistsError: If the file exists and ``overwrite`` is False.
        """
        src = Path(src)
        if not src.is_file():
            raise FileNotFoundError(f"Source file '{src}' does not exist.")
        if edition is not None and not is_edition_name(edition):
            raise ValueError(
                f"Edition '{edition}' must be an ISO date: 2026, 2026-09 or 2026-03-15."
            )
        name = src.name if edition is None else PurePath(edition, src.name)
        dest = self.write_path(name, overwrite=overwrite)
        shutil.copy2(src, dest)
        return dest

    # --- metadata -------------------------------------------------------

    @property
    def metadata_path(self) -> Path | None:
        """Path of the ``metadata.yaml`` file (None for a single file)."""
        return None if self.is_file else self.path / METADATA_FILE

    def metadata(self) -> dict | None:
        """Reads and validates ``metadata.yaml``; None if there is none.

        Raises:
            MetadataError: If the file is invalid.
        """
        path = self.metadata_path
        if path is None or not path.is_file():
            return None
        data = load_metadata(path)
        problems = validate_metadata(data)
        if problems:
            raise MetadataError(path, problems)
        return data

    def geometry(self) -> GeometrySettings:
        """CRS and precision expected of the geometries of the dataset: those of
        ``catalog.yaml``, replaced by the ``geometry`` key of its
        ``metadata.yaml``. Both may be None; cataloghelpers does not write the
        files, give these values to the code that does.

        Raises:
            MetadataError: If ``catalog.yaml`` or ``metadata.yaml`` is invalid.
        """
        root = self.path.parents[2]
        return geometry_settings(load_settings(root), self.metadata())

    def write_metadata_template(self, *, overwrite: bool = False) -> Path:
        """Writes a ``metadata.yaml`` to fill in, and returns its path.

        Raises:
            ValueError: If the dataset is a single file.
            FileExistsError: If the file exists and ``overwrite`` is False.
        """
        path = self.metadata_path
        if path is None:
            raise ValueError(f"{self!r} is a single file: move it into a folder.")
        if path.exists() and not overwrite:
            raise FileExistsError(f"'{path}' already exists (use overwrite=True).")
        path.write_text(TEMPLATE, encoding="utf-8")
        return path

    # --- retention ------------------------------------------------------

    def purgeable(self) -> list[Path]:
        """What the retention of ``metadata.yaml`` lets ``purge()`` delete.

        With ``retention: {keep: N}``, the edition folders older than the N
        most recent ones. With ``retention: {max_size: S}``, for a dataset
        without edition folders (a cache of files), the files downloaded the
        longest ago (oldest modification time) until the others take S or
        less. An empty list without retention, or for a Data dataset.
        """
        data = self.metadata()
        if self.category is not Category.SOURCES or self.is_file:
            return []
        keep = retention_keep(data)
        if keep is not None:
            editions = self.editions()
            return [self.path / e for e in editions[: max(len(editions) - keep, 0)]]
        max_size = retention_max_size(data)
        if max_size is None or self.editions():
            return []
        files = [(p, p.stat()) for p in self._cached_files(data)]
        files.sort(key=lambda f: (f[1].st_mtime_ns, f[0].as_posix()))
        total = sum(stat.st_size for _, stat in files)
        oldest = []
        for path, stat in files:
            if total <= max_size:
                break
            oldest.append(path)
            total -= stat.st_size
        return oldest

    def _cached_files(self, data: dict) -> list[Path]:
        """The files counted and purged by ``max_size``: not the files of the
        catalog, the documentation, hidden files or unfinished downloads."""
        documentation = {self.path / name for name in data.get("documentation") or []}
        return [
            p
            for p in self.path.rglob("*")
            if p.is_file()
            and all(is_visible(part) for part in p.relative_to(self.path).parts)
            and p.name not in CATALOG_FILES
            and p.suffix.lower() not in PARTIAL_SUFFIXES
            and p not in documentation
        ]

    def purge(self, *, apply: bool = False) -> list[Path]:
        """Deletes what is beyond the retention, with ``apply=True``.

        Without ``apply``, only returns the edition folders (``keep``) or the
        files (``max_size``) that would be deleted, see ``purgeable()``. Only a
        Sources dataset that can be downloaded again (a ``download``
        configuration in ``metadata.yaml``) is purged.

        Raises:
            ValueError: If the dataset is not a Sources folder, has no
                ``retention`` or no ``download`` configuration, or has
                ``max_size`` and edition folders.
            MetadataError: If ``metadata.yaml`` is invalid.
        """
        if self.category is not Category.SOURCES or self.is_file:
            raise ValueError(f"{self!r}: only Sources datasets are purged.")
        data = self.metadata()
        if retention_keep(data) is None and retention_max_size(data) is None:
            raise ValueError(f"{self!r} has no retention in its metadata.yaml.")
        if not is_downloadable(data):
            raise ValueError(
                f"{self!r} cannot be downloaded again: add its download "
                "configuration to metadata.yaml before purging."
            )
        if retention_max_size(data) is not None and self.editions():
            raise ValueError(
                f"{self!r}: max_size applies to a dataset without editions."
            )
        paths = self.purgeable()
        if apply:
            for path in paths:
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
        return paths

    def compact(
        self, pattern: str = "*", *, edition: str | None = None, apply: bool = False
    ) -> list[Path]:
        """Zips the files of a Sources dataset, with ``apply=True``.

        ``trips.csv`` becomes ``trips.csv.zip``, in the same folder: editions do
        not change. GDAL and pandas read ``.csv.zip``, ``.gpkg.zip`` and
        ``.shp.zip`` files as they are, and ``unzipped()`` extracts them for any
        other reader. The files of a shapefile go in one archive.

        Only formats that are not compressed are zipped (CSV, GeoPackage,
        shapefile, GeoJSON…); the others, the documentation and the files of the
        catalog stay as they are. A file is deleted once its archive has been read
        again and compared to it. After an interruption, call it again.

        Args:
            pattern (str): A glob pattern on the file names.
            edition (str): Only the files of this edition folder.
            apply (bool): Without it, nothing is written.

        Returns:
            The files zipped, or that would be; the main file of a shapefile.

        Raises:
            ValueError: If the dataset is not a Sources folder, or a GeoPackage is
                open in another program.
            NotFoundError: If the edition doesn't exist.
            FileExistsError: If an archive exists with another content.
            MetadataError: If ``metadata.yaml`` is invalid.
        """
        if self.category is not Category.SOURCES or self.is_file:
            raise ValueError(f"{self!r}: only the folders of Sources are compacted.")
        data = self.metadata() or {}
        documentation = {self.path / name for name in data.get("documentation") or []}
        chosen = set(self.files(pattern, edition=edition))
        groups = compact_groups(self.files(edition=edition), documentation)
        groups = {main: files for main, files in groups.items() if main in chosen}
        if apply:
            for main, files in groups.items():
                compact_files(main, files)
        return list(groups)

    def provenance(self) -> dict | None:
        """The most recent valid provenance block of the Parquet files.

        Read from the file footers (see provenancehelpers); None if no file
        has a valid block.
        """
        from .stac import latest_provenance, parquet_info

        return latest_provenance(parquet_info(f) for f in self.files("*.parquet"))

    def columns(self) -> dict[str, dict]:
        """The documentation of the columns, by name.

        Read from the field metadata of the first Parquet file and from the
        ``columns`` key of ``metadata.yaml``, which replaces the documentation
        of the files column by column. The columns of the files come first,
        in their order. Only documented columns are returned.

        Raises:
            MetadataError: If ``metadata.yaml`` is invalid.
        """
        from .columns import merge_columns
        from .stac import parquet_info

        files = self.files("*.parquet")
        info = parquet_info(files[0]) if files else None
        return merge_columns(
            [name for name, _ in info.columns] if info else [],
            info.documented if info else {},
            (self.metadata() or {}).get("columns"),
        )

    def columns_template(self) -> str:
        """The ``columns`` key of a ``metadata.yaml``, to paste and fill in.

        Lists the columns of the first Parquet file with their type (as a
        comment) and their current documentation; the undocumented ones get
        an empty description to fill in. Nothing is written.

        Raises:
            ValueError: If the dataset has no Parquet file.
            MetadataError: If ``metadata.yaml`` is invalid.
        """
        from .columns import columns_template

        schema = self.schema()
        if schema is None:
            raise ValueError(f"{self!r} has no Parquet file.")
        return columns_template([tuple(c) for c in schema], self.columns())

    def styles(self) -> dict[str, dict]:
        """The QGIS styles declared by the ``styles`` key of ``metadata.yaml``.

        By name, a dict: ``path`` (Path of the ``.qml`` file, in the ``_styles``
        folder), ``default`` (bool) and ``description``. The existence of the
        files is checked by ``check()``.

        Raises:
            MetadataError: If ``metadata.yaml`` is invalid.
        """
        from .styles import STYLES_FOLDER

        return {
            name: {
                "path": self.path / STYLES_FOLDER / style["file"],
                "default": style.get("default", False),
                "description": style.get("description", ""),
            }
            for name, style in ((self.metadata() or {}).get("styles") or {}).items()
        }

    def collection(self) -> dict:
        """The STAC collection of the dataset (see ``stac.collection``)."""
        from .stac import collection

        return collection(self)

    def readme(self) -> str:
        """The README generated from ``metadata.yaml`` and the files."""
        from .readme import readme

        return readme(self, self.collection())

    def write_readme(self) -> Path:
        """Writes ``README.md`` in the dataset folder and returns its path.

        Raises:
            FileExistsError: If a ``README.md`` not generated by cataloghelpers
                exists (it is never overwritten).
        """
        from .readme import GENERATED_MARK

        content = self.readme()
        path = self.path / "README.md"
        if path.exists() and not path.read_text(encoding="utf-8").startswith(
            GENERATED_MARK
        ):
            raise FileExistsError(
                f"'{path}' was not generated by cataloghelpers: remove or rename it."
            )
        path.write_text(content, encoding="utf-8")
        return path

    def check(self) -> list["Issue"]:
        """Checks the dataset, as ``Catalog.check()`` does for the catalog.

        Returns the problems found, sorted by path; see ``check.RULES``.
        """
        from .check import check_datasets, read_settings

        root = self.path.parents[2]
        settings, issues = read_settings(root)
        issues += check_datasets(root, self.theme, self.category, [self], settings)
        return sorted(issues, key=lambda i: (_name_key(i.path), i.rule))

    # --- snapshots ------------------------------------------------------

    def schema(self) -> list[list[str]] | None:
        """Columns ``[name, type]`` of the first Parquet file, None if none."""
        from .stac import parquet_info

        files = self.files("*.parquet")
        if not files:
            return None
        return [list(c) for c in parquet_info(files[0]).columns]

    def snapshots(self) -> list["Snapshot"]:
        """The snapshots of the dataset, oldest first.

        Raises:
            ValueError: If a manifest is invalid.
        """
        from .manifest import manifest_files, read_snapshot

        if self.is_file:
            return []
        snapshots = [read_snapshot(p) for p in manifest_files(self.path)]
        return sorted(snapshots, key=lambda s: (s.number, s.created))

    def latest_snapshot(self, tag: str | None = None) -> "Snapshot | None":
        """The last snapshot, or the last one with ``tag``; None if none."""
        snapshots = self.snapshots()
        if tag is not None and tag != "latest":
            snapshots = [s for s in snapshots if tag in s.tags]
        return snapshots[-1] if snapshots else None

    def changes(self) -> dict:
        """What changed since the last snapshot.

        Returns a dict: ``added``, ``removed`` and ``modified`` file paths
        (relative, size or date changed), and ``schema``, the columns
        ``added``, ``removed`` and ``changed``. Everything is new without a
        snapshot.
        """
        from .manifest import _iso, schema_changes

        latest = self.latest_snapshot()
        before = {f["path"]: f for f in (latest.files if latest else [])}
        now = {
            f.relative_to(self.path).as_posix(): f
            for f in self.files()
            if f.name not in CATALOG_FILES
        }
        modified = []
        for path in sorted(set(now) & set(before)):
            stat = now[path].stat()
            entry = before[path]
            same_date = _iso(stat.st_mtime) == entry["modified"]
            if stat.st_size != entry["size"] or not same_date:
                modified.append(path)
        return {
            "added": sorted(set(now) - set(before)),
            "removed": sorted(set(before) - set(now)),
            "modified": modified,
            "schema": schema_changes(latest.schema if latest else None, self.schema()),
        }

    def write_snapshot(
        self,
        tags=(),
        *,
        checksum: bool = False,
        allow_schema_change: bool = False,
        allow_invalid_references: bool = False,
    ) -> "Snapshot":
        """Writes a manifest of the current files of the dataset.

        Call it after writing the files. The manifest is a new file in
        ``_manifest``; existing manifests are never modified.

        The values of the columns of identifiers (``reference`` and ``defines`` in
        their documentation) are read and checked: their format, their coding of
        Paris, Lyon and Marseille, and for a column that defines a type, no null and
        no repeated value in an edition. A warning tells the identifiers absent from
        the Data datasets that define their type. The result is written in the
        manifest, ``references``.

        Args:
            tags: Tags of the snapshot (``"edition-2026"``…); ``latest`` is
                implicit.
            checksum: Adds the SHA-256 of each file (reads every file).
            allow_schema_change: Accepts removed columns and changed types,
                compared with the last snapshot (added columns always are).
            allow_invalid_references: Accepts identifiers that are not those
                declared; ``check()`` still reports them.

        Raises:
            ValueError: If the dataset is a single file, or a tag is invalid.
            SchemaChangeError: If columns were removed or retyped and
                ``allow_schema_change`` is False.
            ReferenceCheckError: If identifiers are not those declared and
                ``allow_invalid_references`` is False.
            MetadataError: If ``metadata.yaml`` is invalid.
        """
        from .manifest import (
            MANIFEST_NAME,
            MANIFEST_VERSION,
            SchemaChangeError,
            check_tags,
            describe_file,
            manifest_files,
            new_manifest_path,
            read_snapshot,
            schema_changes,
        )
        from .references import (
            ReferenceCheckError,
            reference_problems,
            verify,
            warn_unknown,
        )
        from .stac import parquet_info

        if self.is_file:
            raise ValueError(f"{self!r} is a single file: move it into a folder.")
        tags = check_tags(tags)

        files = [f for f in self.files() if f.name not in CATALOG_FILES]
        infos = {f: parquet_info(f) for f in files if f.suffix.lower() == ".parquet"}
        schema = [list(c) for c in infos[min(infos)].columns] if infos else None

        previous = self.latest_snapshot()
        changes = schema_changes(previous.schema if previous else None, schema)
        if previous is not None and (changes["removed"] or changes["changed"]):
            if not allow_schema_change:
                raise SchemaChangeError(changes)
        if schema is None:
            schema_version = None
        elif previous is None or previous.schema_version is None:
            schema_version = 1
        elif any(changes.values()):
            schema_version = previous.schema_version + 1
        else:
            schema_version = previous.schema_version

        checked = verify(self, {f: {n for n, _ in i.columns} for f, i in infos.items()})
        problems = [p for entry in checked for p in reference_problems(entry)]
        if problems and not allow_invalid_references:
            raise ReferenceCheckError(problems)
        warn_unknown(checked)

        entries = []
        for f in files:
            relative = f.relative_to(self.path)
            entry = describe_file(f, relative.as_posix(), checksum, infos.get(f))
            if len(relative.parts) > 1 and is_edition_name(relative.parts[0]):
                entry["edition"] = relative.parts[0]
            partition = _partition_values(relative)
            if partition:
                entry["partition"] = partition
            entries.append(entry)

        numbers = [
            int(MANIFEST_NAME.match(p.name)["number"])
            for p in manifest_files(self.path)
        ]
        number = max(numbers, default=0) + 1
        data = {
            "manifest_version": MANIFEST_VERSION,
            "snapshot": number,
            "created": ph.now(),
            "parent": previous.path.name if previous else None,
            "tags": tags,
            "schema_version": schema_version,
            "schema": schema,
        }
        if previous is not None and any(changes.values()):
            data["schema_changes"] = changes
        if checked:
            data["references"] = checked
        data["files"] = entries

        path = new_manifest_path(self.path, number)
        path.parent.mkdir(exist_ok=True)
        with path.open("x", encoding="utf-8") as f:  # never overwrites
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        return read_snapshot(path)
