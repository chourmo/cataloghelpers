import os
import shutil
import tomllib
import unicodedata
from datetime import datetime
from pathlib import Path, PurePath

from .check import Issue, check_datasets
from .dataset import Dataset
from .manifest import MANIFEST_NAME, manifest_files
from .metadata import MetadataError
from .names import (
    Category,
    _find_dir,
    _find_entry,
    _name_key,
    _relative_parts,
    is_visible,
)
from .space import _key, savings_row, users
from .stac import root_catalog, theme_catalog, write_json

ROOT_VARIABLE = "CATALOGHELPERS_ROOT"
"""Environment variable giving the root of the default catalog."""


def config_path() -> Path:
    """Returns the path of the configuration file read by ``Catalog.default()``.

    ``$XDG_CONFIG_HOME/cataloghelpers/config.toml``, or
    ``~/.config/cataloghelpers/config.toml`` when ``XDG_CONFIG_HOME`` is not set.
    """
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "cataloghelpers" / "config.toml"


class Catalog:
    """A simple directory-based catalog.

    Layout: ``<root>/<theme>/<Sources|Data>/<files>``.

    Theme and category names are compared in Unicode NFC and without case:
    ``"périmètres"`` matches a ``Périmètres`` folder whatever the normalization
    of its name on disk (``"perimetres"``, without accents, does not). Returned
    paths keep the real folder names.
    """

    def __init__(self, path: str | os.PathLike, create: bool = False):
        """
        Opens the catalog stored in a directory.

        Args:
            path (str or path-like): The directory where the catalog is stored.
            create (bool): Creates the directory (and its parents) if it doesn't
                exist. Defaults to False, so that a mistyped or unavailable root
                (an unmounted shared drive) is an error and not a new, empty
                catalog.

        Raises:
            FileNotFoundError: If ``path`` doesn't exist and ``create`` is False.
            NotADirectoryError: If ``path`` exists and is not a directory.
        """
        self.path = Path(path)
        if self.path.exists() and not self.path.is_dir():
            raise NotADirectoryError(f"Catalog root '{self.path}' is not a directory.")
        if not self.path.exists():
            if not create:
                raise FileNotFoundError(
                    f"Catalog root '{self.path}' does not exist "
                    "(use create=True to create it)."
                )
            self.path.mkdir(parents=True)

    @classmethod
    def default(cls, create: bool = False) -> "Catalog":
        """Opens the catalog whose root is set in the user's configuration.

        The root is read, in order, from:

        1. the ``CATALOGHELPERS_ROOT`` environment variable;
        2. the ``root`` key of the configuration file given by ``config_path()``
           (``~/.config/cataloghelpers/config.toml`` by default), for example
           ``root = "~/Data"``. A relative root is relative to the file's folder.

        ``~`` is expanded in both cases.

        Args:
            create (bool): Creates the root if it doesn't exist.

        Raises:
            LookupError: If no root is configured.
            FileNotFoundError: If the root doesn't exist and ``create`` is False.
        """
        root = os.environ.get(ROOT_VARIABLE)
        if root:
            return cls(Path(root).expanduser(), create=create)

        config = config_path()
        if config.is_file():
            with config.open("rb") as f:
                root = tomllib.load(f).get("root")
            if root:
                if not isinstance(root, str):
                    raise ValueError(f"'root' must be a string in '{config}'.")
                return cls(config.parent / Path(root).expanduser(), create=create)

        raise LookupError(
            f"No catalog configured: set the {ROOT_VARIABLE} environment variable, "
            f"or the 'root' key in '{config}'."
        )

    def __repr__(self) -> str:
        return f"Catalog({str(self.path)!r}, themes={self.themes()})"

    def __contains__(self, theme: str) -> bool:
        return self._is_theme_name(theme) and self._theme_dir(theme) is not None

    @staticmethod
    def _is_theme_name(theme: str) -> bool:
        """A theme is a single, visible folder name directly under the root:
        names starting with ``.`` or ``_`` are not themes (see ``is_visible``)."""
        return (
            isinstance(theme, str)
            and bool(theme)
            and is_visible(theme)
            and PurePath(theme).name == theme
        )

    def _theme_dir(self, theme: str) -> Path | None:
        """Returns the real folder of a theme, or None if it doesn't exist."""
        return _find_dir(self.path, theme)

    def _theme_dirs(self) -> list[Path]:
        """Returns the real folders of all themes, sorted without case."""
        return sorted(
            (p for p in self.path.iterdir() if p.is_dir() and is_visible(p.name)),
            key=lambda p: _name_key(p.name),
        )

    def themes(self) -> list[str]:
        """Returns the themes, in NFC, sorted without case.

        Folders starting with ``.`` or ``_`` are ignored, like in datasets: a
        ``_hors_catalogue`` folder can hold files kept out of the catalog. The
        names are in NFC, as typed on a keyboard,
        so that ``"Périmètres" in catalog.themes()`` is True even when the folder
        name is stored decomposed.
        """
        return [unicodedata.normalize("NFC", p.name) for p in self._theme_dirs()]

    def create_theme(self, theme: str) -> Path:
        """Creates a theme with all its category sub-folders. Idempotent.

        If the theme already exists with another case or Unicode normalization,
        its folder is reused.
        """
        if not self._is_theme_name(theme):
            raise ValueError(f"Invalid theme name '{theme}'.")
        theme_path = self._theme_dir(theme)
        if theme_path is None:
            theme_path = self.path / unicodedata.normalize("NFC", theme)
            theme_path.mkdir()
        for cat in Category:
            if _find_dir(theme_path, cat.value) is None:
                (theme_path / cat.value).mkdir()
        return theme_path

    def get_theme_path(
        self, theme: str, category: str | Category | None = None
    ) -> Path:
        """Returns the path to a theme, or to one of its categories."""
        theme_path = self._theme_dir(theme) if self._is_theme_name(theme) else None
        if theme_path is None:
            raise ValueError(f"Theme '{theme}' does not exist in the catalog.")
        if category is None:
            return theme_path

        cat = Category.parse(category)
        cat_path = _find_dir(theme_path, cat.value)
        if cat_path is None:
            raise FileNotFoundError(
                f"Category '{cat.value}' does not exist in theme '{theme_path.name}'."
            )
        return cat_path

    def list_files(
        self, theme: str, category: str | Category, pattern: str = "*"
    ) -> list[Path]:
        """Returns the sorted files of a theme/category matching ``pattern``."""
        base = self.get_theme_path(theme, category)
        return sorted(p for p in base.glob(pattern) if p.is_file())

    def get_file(self, theme: str, category: str | Category, filename: str) -> Path:
        """Returns the path to a file in the catalog.

        Raises:
            ValueError: If ``filename`` points outside its theme/category.
            FileNotFoundError: If the file doesn't exist.
        """
        cat_path = self.get_theme_path(theme, category)
        base = cat_path.resolve()
        file_path = (base / filename).resolve()
        if not file_path.is_relative_to(base):
            raise ValueError(f"'{filename}' points outside the catalog.")
        if not file_path.is_file():
            raise FileNotFoundError(
                f"File '{filename}' does not exist in "
                f"'{cat_path.parent.name}/{cat_path.name}'."
            )
        return file_path

    def write_path(
        self,
        theme: str,
        category: str | Category,
        filename: str | PurePath,
        overwrite: bool = False,
    ) -> Path:
        """Returns the path where to write a new file in the catalog.

        The file itself is not created: the caller writes it, with any library.
        ``filename`` may contain sub-folders (``"2026/roads.parquet"``); the
        missing folders, the category folder included, are created.

        Args:
            theme (str): An existing theme (see ``create_theme``).
            category (str or Category): ``"sources"`` or ``"data"``.
            filename (str or path): Relative path inside the theme/category.
            overwrite (bool): Allows the path of an existing file.

        Raises:
            ValueError: If the theme doesn't exist, or if ``filename`` points
                outside its theme/category.
            FileExistsError: If the file exists and ``overwrite`` is False.
            IsADirectoryError: If the path is an existing folder.
        """
        parts = _relative_parts(filename)
        cat = Category.parse(category)
        theme_path = self.get_theme_path(theme)
        cat_path = _find_dir(theme_path, cat.value) or theme_path / cat.value

        dest = cat_path.joinpath(*parts)
        if dest.is_dir():
            raise IsADirectoryError(f"'{filename}' is a folder.")
        if dest.exists() and not overwrite:
            raise FileExistsError(
                f"'{filename}' already exists in "
                f"'{theme_path.name}/{cat_path.name}' (use overwrite=True)."
            )
        dest.parent.mkdir(parents=True, exist_ok=True)
        return dest

    def add_file(
        self,
        theme: str,
        category: str | Category,
        src: str | os.PathLike,
        overwrite: bool = False,
    ) -> Path:
        """Copies ``src`` into a theme/category and returns the new path.

        The category folder is created if missing.
        """
        src = Path(src)
        if not src.is_file():
            raise FileNotFoundError(f"Source file '{src}' does not exist.")
        dest = self.write_path(theme, category, src.name, overwrite=overwrite)
        shutil.copy2(src, dest)
        return dest

    def find(self, pattern: str) -> list[Path]:
        """Recursively finds files matching ``pattern`` across all themes."""
        return sorted(
            p
            for theme_path in self._theme_dirs()
            for p in theme_path.rglob(pattern)
            if p.is_file()
        )

    # --- datasets ---------------------------------------------------------

    def _category_dir(self, theme: str, category: str | Category) -> Path | None:
        """Returns the category folder of an existing theme, None if missing."""
        theme_path = self.get_theme_path(theme)
        return _find_dir(theme_path, Category.parse(category).value)

    def datasets(self, theme: str, category: str | Category) -> list[Dataset]:
        """Returns the datasets of a theme/category, sorted without case.

        A dataset is a folder of the category (see ``Dataset``), or a single
        file directly in the category folder. Names starting with ``.`` or
        ``_`` are ignored. A missing category folder has no dataset.
        """
        cat = Category.parse(category)
        cat_path = self._category_dir(theme, cat)
        if cat_path is None:
            return []
        theme_name = unicodedata.normalize("NFC", cat_path.parent.name)
        return [
            Dataset(theme_name, cat, p)
            for p in sorted(cat_path.iterdir(), key=lambda p: _name_key(p.name))
            if is_visible(p.name)
        ]

    def dataset(self, theme: str, category: str | Category, name: str) -> Dataset:
        """Returns a dataset by name (compared in NFC and without case).

        Raises:
            ValueError: If the theme or the dataset doesn't exist, or the name
                is ambiguous.
        """
        cat = Category.parse(category)
        cat_path = self._category_dir(theme, cat)
        path = (
            _find_entry(cat_path, name, hidden="._")
            if cat_path is not None and self._is_theme_name(name)
            else None
        )
        if path is None:
            raise ValueError(
                f"Dataset '{name}' does not exist in '{theme}/{cat.value}'."
            )
        theme_name = unicodedata.normalize("NFC", cat_path.parent.name)
        return Dataset(theme_name, cat, path)

    def create_dataset(
        self, theme: str, category: str | Category, name: str
    ) -> Dataset:
        """Creates a dataset folder (and the category folder) and returns it.

        Idempotent: an existing dataset folder, with another case or Unicode
        normalization, is reused. The theme must exist.

        Raises:
            ValueError: If the theme doesn't exist, the name is invalid (empty,
                with a path separator, or starting with ``.`` or ``_``), or a
                file of the same name exists.
        """
        if not self._is_theme_name(name) or not is_visible(name):
            raise ValueError(f"Invalid dataset name '{name}'.")
        cat = Category.parse(category)
        theme_path = self.get_theme_path(theme)
        cat_path = _find_dir(theme_path, cat.value) or theme_path / cat.value
        cat_path.mkdir(exist_ok=True)
        path = _find_entry(cat_path, name, hidden="._")
        if path is None:
            path = cat_path / unicodedata.normalize("NFC", name)
            path.mkdir()
        elif not path.is_dir():
            raise ValueError(f"'{name}' is a file in '{theme}/{cat.value}'.")
        return Dataset(unicodedata.normalize("NFC", theme_path.name), cat, path)

    def all_datasets(self, theme: str | None = None) -> list[Dataset]:
        """Returns the datasets of all themes (or of one), Sources then Data."""
        themes = self.themes() if theme is None else [theme]
        return [
            dataset
            for t in themes
            for category in Category
            for dataset in self.datasets(t, category)
        ]

    def inventory(self, theme: str | None = None) -> list[dict]:
        """Returns one row per dataset, and per edition for datasets with
        editions, as a list of dicts (a table for marimo or pandas).

        Columns: theme, category, dataset, kind (``file``, ``folder``,
        ``editions`` or ``partitioned``), edition, partitions (number of leaf
        partitions), files, size (bytes), modified (most recent file),
        snapshot (number of the last snapshot, read from the manifest names).
        """
        rows = []
        for dataset in self.all_datasets(theme):
            base = {
                "theme": dataset.theme,
                "category": dataset.category.value,
                "dataset": dataset.name,
            }
            snapshot = {"snapshot": None if dataset.is_file else _last_number(dataset)}
            if dataset.is_file:
                rows.append(
                    {**base, "kind": "file", "edition": None, "partitions": 0}
                    | _file_stats([dataset.path])
                    | snapshot
                )
                continue
            editions = dataset.editions()
            if editions:
                for edition in editions:
                    files = dataset.files(edition=edition)
                    rows.append(
                        {**base, "kind": "editions", "edition": edition}
                        | {"partitions": 0}
                        | _file_stats(files)
                        | snapshot
                    )
                continue
            partitions = len(dataset.partitions())
            rows.append(
                {
                    **base,
                    "kind": "partitioned" if partitions else "folder",
                    "edition": None,
                    "partitions": partitions,
                }
                | _file_stats(dataset.files())
                | snapshot
            )
        return rows

    def purge(self, theme: str | None = None, apply: bool = False) -> list[Path]:
        """Deletes the Sources editions beyond their retention, with ``apply=True``.

        Purges the Sources datasets whose ``metadata.yaml`` has a ``retention``
        and a ``download`` configuration (see ``Dataset.purge``); the others
        are left as they are (``check()`` reports a retention without download
        configuration). Without ``apply``, only returns the edition folders
        that would be deleted.
        """
        folders = []
        for dataset in self.all_datasets(theme):
            if dataset.category is not Category.SOURCES or dataset.is_file:
                continue
            try:
                folders.extend(dataset.purge(apply=apply))
            except (ValueError, MetadataError):
                continue  # no retention, no download configuration, invalid metadata
        return folders

    def savings(self, theme: str | None = None) -> list[dict]:
        """Where space could be saved, one row per dataset concerned.

        A list of dicts (a table for marimo or pandas), sorted by ``possible``,
        the largest first; datasets with nothing to save are left out. Sizes
        are in bytes, as reported by the file system (OneDrive files kept
        online only count with their full size).

        Columns: theme, category, dataset; size (all its files); old_editions
        (Sources: editions older than the ``keep`` most recent ones of the
        retention, 1 without retention); purgeable (the part of old_editions
        that ``purge()`` deletes: retention and download configuration);
        downloadable (a ``download`` configuration); used_by (datasets whose
        ``derived_from`` lists it); not_parquet (Data: files in other formats,
        to convert); not_zstd (Data: Parquet files not compressed with ZSTD);
        possible (old_editions + not_parquet + not_zstd: the bytes concerned,
        not the bytes saved, except for purgeable).
        """
        everything = self.all_datasets()
        used = users(everything)
        rows = [
            savings_row(d, used.get(_key(d.theme, d.category, d.name), []))
            for d in self.all_datasets(theme)
        ]
        rows = [r for r in rows if r["possible"]]
        return sorted(rows, key=lambda r: -r["possible"])

    def _described(self, theme: str | None) -> list[Dataset]:
        """Folder datasets with a ``metadata.yaml``."""
        return [
            d
            for d in self.all_datasets(theme)
            if not d.is_file and d.metadata_path.is_file()
        ]

    def write_readmes(self, theme: str | None = None) -> list[Path]:
        """Writes the README of each dataset with a ``metadata.yaml``.

        Returns the written paths. A README not generated by cataloghelpers is
        never overwritten (``FileExistsError``).
        """
        return [d.write_readme() for d in self._described(theme)]

    def write_stac(
        self,
        theme: str | None = None,
        description: str = "Data catalog.",
    ) -> list[Path]:
        """Writes the STAC files of the datasets with a ``metadata.yaml``.

        ``collection.json`` in each of these datasets, ``catalog.json`` in their
        themes and at the root. Links are relative: the catalog can be moved or
        copied as it is. Returns the written paths.

        Args:
            theme (str): Only this theme (the root catalog still links to all
                the themes that have a ``catalog.json``).
            description (str): Description of the root catalog.
        """
        written = []
        by_theme: dict[str, list[Dataset]] = {}
        for d in self._described(theme):
            written.append(write_json(d.path / "collection.json", d.collection()))
            by_theme.setdefault(d.theme, []).append(d)

        for name, datasets in by_theme.items():
            folder = self.get_theme_path(name)
            written.append(
                write_json(folder / "catalog.json", theme_catalog(name, datasets))
            )

        themes = {
            unicodedata.normalize("NFC", p.name): p.name
            for p in self._theme_dirs()
            if (p / "catalog.json").is_file()
        }
        written.append(
            write_json(self.path / "catalog.json", root_catalog(themes, description))
        )
        return written

    def check(self, theme: str | None = None) -> list[Issue]:
        """Checks the layout of the catalog (or of one theme).

        Returns the problems found, sorted by path; see ``check.RULES``. The
        schemas of the Parquet files of a Data dataset are read (footers only).
        """
        themes = self.themes() if theme is None else [theme]
        issues = []
        for t in themes:
            for category in Category:
                datasets = self.datasets(t, category)
                issues.extend(check_datasets(self.path, t, category, datasets))
        return sorted(issues, key=lambda i: (_name_key(i.path), i.rule))


def _last_number(dataset: Dataset) -> int | None:
    numbers = [
        int(MANIFEST_NAME.match(p.name)["number"]) for p in manifest_files(dataset.path)
    ]
    return max(numbers, default=None)


def _file_stats(files: list[Path]) -> dict:
    stats = [f.stat() for f in files]
    return {
        "files": len(stats),
        "size": sum(s.st_size for s in stats),
        "modified": (
            datetime.fromtimestamp(max(s.st_mtime for s in stats)).astimezone()
            if stats
            else None
        ),
    }
