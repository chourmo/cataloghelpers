import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePath

from .metadata import (
    METADATA_FILE,
    TEMPLATE,
    MetadataError,
    load_metadata,
    validate_metadata,
)
from .names import Category, is_visible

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

    def latest(self) -> str:
        """Returns the most recent edition.

        Raises:
            LookupError: If the dataset has no edition.
        """
        editions = self.editions()
        if not editions:
            raise LookupError(f"{self!r} has no edition.")
        return editions[-1]

    def edition_path(self, edition: str | None = None) -> Path:
        """Returns the folder of an edition, the latest one by default.

        Raises:
            LookupError: If ``edition`` is None and the dataset has no edition.
            FileNotFoundError: If the edition doesn't exist.
        """
        edition = self.latest() if edition is None else edition
        if edition not in self.editions():
            raise FileNotFoundError(f"Edition '{edition}' does not exist in {self!r}.")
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
        self, pattern: str = "*", edition: str | None = None, **filters
    ) -> list[Path]:
        """Returns the sorted files of the dataset matching ``pattern``.

        Args:
            pattern (str): A glob pattern on the file names.
            edition (str): Only the files of this edition (see ``editions()``).
            **filters: Partition values, ``year=2026``: only the files whose
                partition folders have these values (compared as strings).

        Raises:
            ValueError: If a filter key is not a partition key.
        """
        if self.is_file:
            if edition is not None or filters:
                raise ValueError(f"{self!r} is a single file.")
            return [self.path] if PurePath(self.path.name).match(pattern) else []

        unknown = set(filters) - set(self.partition_keys())
        if unknown:
            raise ValueError(f"Unknown partition keys: {sorted(unknown)}.")
        base = self.path if edition is None else self.edition_path(edition)
        wanted = {k: str(v) for k, v in filters.items()}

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

    def write_metadata_template(self, overwrite: bool = False) -> Path:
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

    def provenance(self) -> dict | None:
        """The most recent valid provenance block of the Parquet files.

        Read from the file footers (see provenancehelpers); None if no file
        has a valid block.
        """
        from .stac import latest_provenance, parquet_info

        return latest_provenance(parquet_info(f) for f in self.files("*.parquet"))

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
