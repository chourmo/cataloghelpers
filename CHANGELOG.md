# Changelog

Changes of cataloghelpers, by version. Versions are published on the
`https://prefix.dev/urbandev` conda channel. Changes that can break existing code
are marked **breaking**.

## 0.3.0 (2026-12-23)

- New dependency: pyarrow (>=24), to read the schemas of Parquet files.
- Datasets: a folder of a theme/category, `<theme>/<Sources|Data>/<dataset>/`,
  or a single file directly in the category folder. Names starting with `.` or
  `_` are ignored, as by pyarrow.
  - `Catalog.datasets(theme, category)`, `Catalog.dataset(theme, category,
    name)` (NFC and case-insensitive), `Catalog.create_dataset(...)`,
    `Catalog.all_datasets(theme=None)`.
  - `Dataset.editions()`, `latest()`, `edition_path(edition=None)`,
    `new_edition(edition)`: editions of a Sources dataset are sub-folders named
    by an ISO date (`2026`, `2026-09`, `2026-03-15`); `is_edition_name()`.
  - `Dataset.partitions()`, `partition_keys()`, `partition_path(**values)`:
    Hive partitions `key=value` (keys in English, as `year`, `week`), as written
    by urbantransit.
  - `Dataset.files(pattern="*", edition=None, **filters)`: files of the dataset,
    filtered by edition and partition values (`year=2026`).
- `Catalog.inventory(theme=None)`: one row per dataset (and per edition), as a
  list of dicts: theme, category, dataset, kind, edition, partitions, files,
  size, modified.
- `Catalog.check(theme=None)`: the problems of the layout, as `Issue` objects
  (theme, category, path, rule, message); rules in `RULES`: loose files,
  formats other than Parquet and COG in Data, notebooks and temporary files,
  spaces and version numbers in names, edition names, Hive partitions,
  empty datasets, Parquet schemas that differ within a dataset.

## 0.2.0 (2026-12-23)

- **breaking** `Catalog(path)` no longer creates a missing root: it raises
  `FileNotFoundError`, so that a mistyped or unavailable root (an unmounted shared
  drive) does not become a new, empty catalog. Use `Catalog(path, create=True)`
  to create it. A root that is a file raises `NotADirectoryError` (was
  `FileExistsError`).
- New `Catalog.default()`: opens the catalog whose root is given by the
  `CATALOGHELPERS_ROOT` environment variable, or else by the `root` key of
  `~/.config/cataloghelpers/config.toml` (`$XDG_CONFIG_HOME` is respected; see
  `config_path()`).
- Theme and category names are compared in Unicode NFC and without case:
  `"périmètres"` finds a `Périmètres` folder whose name is stored decomposed
  (NFD), as macOS and OneDrive may do. Returned paths keep the real folder
  names; several folders matching the same name raise `ValueError`.
- `themes()` returns the names in NFC, sorted without case.
- `create_theme()` reuses an existing theme folder written with another case or
  normalization, and creates new folders in NFC.
- New `write_path(theme, category, filename, overwrite=False)`: the path where to
  write a new file, possibly in sub-folders, with a lexical check that it stays
  in its theme/category; creates the missing folders, refuses an existing file
  unless `overwrite=True`; the theme must exist.
- `add_file()` creates a missing category folder.
- `Category` is a `StrEnum`: `str(Category.DATA)` is `"Data"`.
- Package: ruff (lint and format), CI on the latest versions and on the oldest
  supported Python (3.11), this changelog.
