# Changelog

Changes of cataloghelpers, by version. Versions are published on the
`https://prefix.dev/urbandev` conda channel. Changes that can break existing code
are marked **breaking**.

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
