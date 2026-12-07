import shutil
from enum import Enum
from pathlib import Path


class Category(str, Enum):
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
    """

    def __init__(self, path: str | Path):
        """
        Initializes the Catalog with a path to a directory.

        Args:
            path (str or Path): The directory where the catalog is stored.
                It is created if it doesn't exist.

        Raises:
            FileExistsError: If ``path`` exists and is not a directory.
        """
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)

    def __repr__(self) -> str:
        return f"Catalog({str(self.path)!r}, themes={self.themes()})"

    def __contains__(self, theme: str) -> bool:
        return self._is_theme_name(theme) and (self.path / theme).is_dir()

    @staticmethod
    def _is_theme_name(theme: str) -> bool:
        """A theme is a single, visible folder name directly under the root."""
        return (
            bool(theme)
            and not theme.startswith(".")
            and Path(theme).name == theme
        )

    def themes(self) -> list[str]:
        """Returns the sorted list of themes (hidden folders are ignored)."""
        return sorted(
            p.name
            for p in self.path.iterdir()
            if p.is_dir() and not p.name.startswith(".")
        )

    def create_theme(self, theme: str) -> Path:
        """Creates a theme with all its category sub-folders. Idempotent."""
        if not self._is_theme_name(theme):
            raise ValueError(f"Invalid theme name '{theme}'.")
        theme_path = self.path / theme
        for cat in Category:
            (theme_path / cat.value).mkdir(parents=True, exist_ok=True)
        return theme_path

    def get_theme_path(
        self, theme: str, category: str | Category | None = None
    ) -> Path:
        """Returns the path to a theme, or to one of its categories."""
        if theme not in self:
            raise ValueError(f"Theme '{theme}' does not exist in the catalog.")

        theme_path = self.path / theme
        if category is None:
            return theme_path

        cat = Category.parse(category)
        cat_path = theme_path / cat.value
        if not cat_path.is_dir():
            raise FileNotFoundError(
                f"Category '{cat.value}' does not exist in theme '{theme}'."
            )
        return cat_path

    def list_files(
        self, theme: str, category: str | Category, pattern: str = "*"
    ) -> list[Path]:
        """Returns the sorted files of a theme/category matching ``pattern``."""
        base = self.get_theme_path(theme, category)
        return sorted(p for p in base.glob(pattern) if p.is_file())

    def get_file(
        self, theme: str, category: str | Category, filename: str
    ) -> Path:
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
                f"File '{filename}' does not exist in '{theme}/{cat_path.name}'."
            )
        return file_path

    def add_file(
        self,
        theme: str,
        category: str | Category,
        src: str | Path,
        overwrite: bool = False,
    ) -> Path:
        """Copies ``src`` into a theme/category and returns the new path."""
        src = Path(src)
        if not src.is_file():
            raise FileNotFoundError(f"Source file '{src}' does not exist.")
        dest = self.get_theme_path(theme, category) / src.name
        if dest.exists() and not overwrite:
            raise FileExistsError(
                f"'{dest.name}' already exists (use overwrite=True)."
            )
        shutil.copy2(src, dest)
        return dest

    def find(self, pattern: str) -> list[Path]:
        """Recursively finds files matching ``pattern`` across all themes."""
        return sorted(
            p
            for theme in self.themes()
            for p in (self.path / theme).rglob(pattern)
            if p.is_file()
        )
