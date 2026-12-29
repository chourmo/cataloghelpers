import unicodedata
from enum import StrEnum
from pathlib import Path, PurePath

CATALOG_FILES = frozenset(
    {"metadata.yaml", "README.md", "collection.json", "catalog.json"}
)
"""Files of the catalog itself, allowed beside the data of a dataset."""


class NotFoundError(LookupError):
    """Something asked for is not in the catalog: a theme, a category folder,
    a dataset or an edition."""


def is_visible(name: str) -> bool:
    """False for names ignored in datasets: starting with ``.`` or ``_``.

    pyarrow ignores the same names when it reads a dataset.
    """
    return not name.startswith((".", "_"))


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
    return _find_entry(parent, name, dirs_only=True)


def _find_entry(
    parent: Path, name: str, dirs_only: bool = False, hidden: str = "."
) -> Path | None:
    """Returns the entry of ``parent`` matching ``name`` (see ``_find_dir``).

    Entries whose name starts with one of the ``hidden`` characters are ignored.

    Raises:
        ValueError: If several entries match.
    """
    key = _name_key(name)
    matches = [
        p
        for p in parent.iterdir()
        if not p.name.startswith(tuple(hidden))
        and (p.is_dir() or not dirs_only)
        and _name_key(p.name) == key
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
    # anchor: a drive or a leading separator; on Windows "/x" is not absolute
    if path.anchor or not parts or ".." in parts:
        raise ValueError(f"'{filename}' points outside the catalog.")
    return parts


class Category(StrEnum):
    """Sub-folders allowed inside a theme: ``Category.SOURCES`` (``"Sources"``,
    files as published) and ``Category.DATA`` (``"Data"``, Parquet files).

    Methods taking a category also accept a string, without case:
    ``"sources"``, ``"Data"``.
    """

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
