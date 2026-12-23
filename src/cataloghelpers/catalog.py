import os
import shutil
import tomllib
import unicodedata
from enum import StrEnum
from pathlib import Path, PurePath

ROOT_VARIABLE = "CATALOGHELPERS_ROOT"
"""Environment variable giving the root of the default catalog."""


def config_path() -> Path:
    """Returns the path of the configuration file read by ``Catalog.default()``.

    ``$XDG_CONFIG_HOME/cataloghelpers/config.toml``, or
    ``~/.config/cataloghelpers/config.toml`` when ``XDG_CONFIG_HOME`` is not set.
    """
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "cataloghelpers" / "config.toml"


def _name_key(name: str) -> str:
    """Key to compare names: Unicode NFC, case-insensitive.

    macOS and OneDrive may store accented names decomposed (NFD), while a name
    typed on a keyboard is composed (NFC).
    """
    return unicodedata.normalize("NFC", name).casefold()


def _find_dir(parent: Path, name: str) -> Path | None:
    """Returns the visible sub-folder of ``parent`` matching ``name``.

    Names are compared in NFC and without case; the returned path keeps the real
    name of the folder.

    Raises:
        ValueError: If several folders match (possible on a case-sensitive file
            system).
    """
    key = _name_key(name)
    matches = [
        p
        for p in parent.iterdir()
        if p.is_dir() and not p.name.startswith(".") and _name_key(p.name) == key
    ]
    if len(matches) > 1:
        names = ", ".join(sorted(p.name for p in matches))
        raise ValueError(f"'{name}' is ambiguous in '{parent}': {names}.")
    return matches[0] if matches else None


def _relative_parts(filename: str | PurePath) -> tuple[str, ...]:
    """Checks that ``filename`` is a relative path that stays in its folder.

    The check is lexical (no access to the file system).

    Raises:
        ValueError: If ``filename`` is empty, absolute or contains ``..``.
    """
    path = PurePath(filename)
    parts = tuple(p for p in path.parts if p != ".")
    if path.is_absolute() or path.drive or not parts or ".." in parts:
        raise ValueError(f"'{filename}' points outside the catalog.")
    return parts


class Category(StrEnum):
    """Sub-folders allowed inside a theme."""

    SOURCES = "Sources"
    DATA = "Data"

    @classmethod
    def parse(cls, value: "str | Category") -> "Category":
        """Converts a case-insensitive string (or a Category) to a Category."""
        if isinstance(value, Category):
            return value
        try:
            return cls(value.capitalize())
        except ValueError:
            valid = ", ".join(c.value for c in cls)
            raise ValueError(
                f"Category '{value}' is not valid. Must be one of: {valid}."
            ) from None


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
        """A theme is a single, visible folder name directly under the root."""
        return (
            isinstance(theme, str)
            and bool(theme)
            and not theme.startswith(".")
            and PurePath(theme).name == theme
        )

    def _theme_dir(self, theme: str) -> Path | None:
        """Returns the real folder of a theme, or None if it doesn't exist."""
        return _find_dir(self.path, theme)

    def _theme_dirs(self) -> list[Path]:
        """Returns the real folders of all themes, sorted without case."""
        return sorted(
            (
                p
                for p in self.path.iterdir()
                if p.is_dir() and not p.name.startswith(".")
            ),
            key=lambda p: _name_key(p.name),
        )

    def themes(self) -> list[str]:
        """Returns the themes, in NFC, sorted without case.

        Hidden folders are ignored. The names are in NFC, as typed on a keyboard,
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
