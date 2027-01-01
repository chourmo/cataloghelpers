# Changelog

Changes of cataloghelpers, by version. Versions are published on the
`https://prefix.dev/urbandev` conda channel. Changes that can break existing code
are marked **breaking**.

## 1.4.0 (2027-01-01)

- A `catalog.yaml` at the root of the catalog gives the default CRS and precision
  of the geometries; the `geometry` key of a `metadata.yaml` replaces them.
  `Catalog.geometry()` and `Dataset.geometry()` give them to the code that writes
  the files, and `check()` reports the Data files that do not follow them (new
  rules `settings`, `crs` and `precision`).
- Earlier versions report the `geometry` key of a `metadata.yaml` as unknown.

## 1.3.0 (2026-12-31)

- `Dataset.compact()` and `Catalog.compact()` zip the files of the Sources, one
  archive per file (`trips.csv.zip`), without changing the editions. Nothing is
  written without `apply=True`, and a file is deleted once its archive has been
  compared to it.
- `Dataset.unzipped()` gives the files to read, zipped or not, for the time of a
  `with` block.

## 1.2.1 (2026-12-31)

- The INSEE codes of foreign countries (`99138`) are accepted in the columns of
  communes: `write_snapshot()` doesn't say that they are unknown.

## 1.2.0 (2026-12-31)

- `Dataset.select()` returns a `View` of a Data dataset (columns, edition,
  partitions, zone), read by `View.read()`. A `Zone` can be an entity of a
  dataset (`Catalog.zone()`): a commune, an EPCI, a department, a region.
- `explode` gives one row per element of a nested column, such as the municipal
  arrondissements of a commune.
- `Catalog.export_geopackage()` writes views and tables already computed to a new
  GeoPackage. Needs pyogrio, shapely and pyproj (`export` extra).
- `metadata.yaml`: `styles`, the QGIS styles of a dataset (`Dataset.styles()`),
  copied into the export, and checked by the `styles` rule of `check()`.
- Columns of identifiers: `reference`, `reference_edition` and `defines` in the
  documentation of a column give the type of its codes (commune, with or without
  arrondissements, IRIS, BD TOPO, BAN, RNB, or a type defined by a dataset; see
  `REFERENCE_TYPES`). They limit a table without geometry to a zone.
- `write_snapshot()` checks the values of these columns, and refuses those that are
  not of the declared type (`allow_invalid_references=True` accepts them). The
  result is in the manifest (`Snapshot.references`); `check()` has a `references`
  rule.
- Needs provenancehelpers 0.3.
- Documentation: two tutorials, on the columns of identifiers and on the views, zones
  and export to QGIS.

## 1.1.1 (2026-12-29)

- The conda package constrains pyproj (`>=3.7.1,<4`) when it is installed,
  and pip has it as the `geo` extra. Tests also run on macOS and Windows.
- Windows: `write_path` refuses a name starting with a separator, such as
  `/tmp/x.csv`, which pointed to the root of the drive; same check for the
  documentation of `metadata.yaml`.

## 1.1.0 (2026-12-29)

- `retention: {max_size: 20 GB}` in `metadata.yaml`, instead of `keep`: a size
  limit for a Sources dataset without editions (a cache of files). `purge()`
  deletes the files downloaded the longest ago.

## 1.0.0 (2026-12-23)

- Documentation site, built with Sphinx and published on GitHub Pages:
  <https://chourmo.github.io/cataloghelpers/>. User guide (the README), API
  reference and four tutorials: a simple dataset, a dataset produced by a
  library, maintaining the catalog, usage by an AI agent. The code of the
  tutorials is run by the tests.
- Docstrings of `Dataset`, `Snapshot` and `Category` describe their
  attributes.
- The API is considered stable: changes that break it will need a 2.0.0.

## 0.10.0 (2026-12-23)

Cleaning of the API before 1.0.0, without deprecation period.

- **breaking**: `Dataset.files()` filters partitions with `where={"year": 2026}`
  instead of keyword arguments, so that a partition key may be named
  `edition` (or `pattern`); `edition=` is only the edition folder.
- **breaking**: `Catalog.get_theme_path()` is renamed `theme_path()`, and
  `Dataset.latest()` `latest_edition()` (not to be confused with
  `latest_snapshot()`).
- **breaking**: `Catalog.add_file()` and `Catalog.list_files()` are removed:
  they worked on loose files of a category folder, reported by `check()`.
  Use `Dataset.add_file(src, edition=None)` and `Dataset.files()`.
- **breaking**: `Catalog.write_path()` and `Catalog.get_file()` are removed:
  the catalog handles themes and datasets, the datasets handle files. Use
  `Dataset.write_path(filename)` (where to write a file of the dataset,
  sub-folders created) and `Dataset.files()`.
- **breaking**: `Catalog.datasets(theme=None, category=None)` replaces
  `datasets(theme, category)` and `all_datasets(theme)`.
- **breaking**: `NotFoundError` (a `LookupError`) for a theme, category folder,
  dataset or edition missing from the catalog, instead of `ValueError`,
  `FileNotFoundError` or `LookupError`. An invalid dataset name raises
  `ValueError` in `Catalog.dataset()` too.
- **breaking**: the options are keyword-only: `create`, `overwrite`, `apply`,
  `checksum`, `allow_schema_change`, `description`, and `edition` and `where`
  of `Dataset.files()`.
- `Catalog.find()` ignores the files and folders starting with `.` or `_`
  (manifests), as the rest of the catalog.
- `Catalog.dataset("theme/category/name")` accepts a reference, and
  `Dataset.ref` gives it; `"theme/category/name" in catalog` tests that a
  dataset exists.
- `Dataset.check()` checks one dataset.
- `Catalog.summary()`: a compact Markdown index of the datasets (title, layout,
  size, columns, notes), to read in one go, for example by an AI agent.

## 0.9.0 (2026-12-23)

- Documentation of the columns: read from the field metadata of the Parquet
  files (written with provenancehelpers 0.2.0) and from the new `columns` key
  of `metadata.yaml` (validated), which wins column by column.
- `Dataset.columns()` and `Dataset.columns_template()`, the `columns` key to
  paste into `metadata.yaml`, prefilled with the current documentation.
- The README shows the description, unit and source column of the columns and
  lists their codes; the STAC `table:columns` give the descriptions.
- `check()` rule `columns`: a documented column absent from the files, or
  undocumented columns in a partly documented Data dataset.
- The metadata template shows the `columns` key.
- Requires provenancehelpers 0.2.0 or later.

## 0.8.0 (2026-12-23)

- Declared partitioning of a Data dataset: `partitioning` in `metadata.yaml`
  maps a partition key to a column and a transform (`identity`, `year`,
  `month`, `day`), as Iceberg's partition specs; validated, shown in the README
  and in the STAC collection (`cataloghelpers:partitioning`).
- `check()` rule `partitioning`: a declared key that is not a partition folder,
  a declaration in Sources, or a Parquet file whose min/max statistics of the
  column do not give the values of its folders.
- The metadata template shows the `partitioning` key.

## 0.7.0 (2026-12-23)

- Retention of the editions of Sources: `retention: {keep: N}` in
  `metadata.yaml` (validated: N is 1 or more).
- `Dataset.purgeable()`, `Dataset.purge(apply=False)` and
  `Catalog.purge(theme=None, apply=False)`: the edition folders beyond the
  retention, deleted with `apply=True` only. Only Sources datasets with a
  non-empty `download` configuration are purged; the `keep` most recent
  editions are always kept.
- `Catalog.savings(theme=None)`: where space could be saved, one row per
  dataset concerned (old editions, purgeable editions, Data files not in
  Parquet, Parquet files not compressed with ZSTD, datasets derived from it).
- `check()` rules: `purgeable` (edition beyond the retention) and `retention`
  (retention in a Data dataset, or without a download configuration).
- The metadata template shows the `retention` key.

## 0.6.1 (2026-12-23)

- Theme folders whose name starts with `_` are now ignored, like the other
  folders of the catalog: `themes()`, `find()`, `check()`, `inventory()`,
  `all_datasets()` and `write_stac()` skip them, `"_x" in catalog` is False and
  `create_theme("_x")` raises `ValueError`. A `_hors_catalogue` folder at the
  root was listed as a theme. **breaking** only for a theme named with a
  leading `_`, which is no longer reachable.

## 0.6.0 (2026-12-23)

- Snapshots, append-only manifests as in Iceberg, in
  `<dataset>/_manifest/<number>-<id>.json` (ignored by `files()` and pyarrow):
  - `Dataset.write_snapshot(tags=(), checksum=False, allow_schema_change=False)`
    lists the files of the dataset (path, size, date of change, edition,
    partition; for Parquet files the row count, GeoParquet version and bbox;
    SHA-256 with `checksum=True`) and the Parquet schema with its version.
    Existing manifests are never modified; unique names keep two snapshots
    written at the same time.
  - Columns removed or retyped since the last snapshot raise
    `SchemaChangeError` unless `allow_schema_change=True`; any schema change
    increments `schema_version`.
  - `Dataset.snapshots()`, `latest_snapshot(tag=None)` (a tag designates the
    last snapshot that carries it; `latest` is implicit), `changes()` (files
    added, removed or modified, and schema changes since the last snapshot),
    `schema()`.
- `inventory()`: `snapshot` column (number of the last snapshot).
- README: "Snapshot" row; STAC: `cataloghelpers:snapshot` and
  `cataloghelpers:schema_version`.
- `check()` rules: `manifest` (invalid manifest, number written twice) and
  `schema-change` (columns removed or retyped since the last snapshot).

## 0.5.0 (2026-12-23)

- New dependency: provenancehelpers (>=0.1.0, urbandev channel), the
  provenance block stored in the `provenance` key of the Parquet metadata.
- `Dataset.provenance()`: the most recent valid provenance block of the
  Parquet files of a dataset (footers only).
- STAC: the provenance is added to the collection, with the processing
  extension (v1.2.0): a provider with the `processor` role, its
  `processing:software`, `processing:datetime` and `processing:lineage`;
  `processing:datetime` on each Parquet asset; `derived_from` links to the
  `dataset` of the sources, besides those of `metadata.yaml`.
- README: "Produced by", "Source file" and "Steps" rows.
- `check()` rule `provenance`: a Parquet file with an invalid provenance block,
  as the blocks written by urbanstreets before provenancehelpers.

## 0.4.0 (2026-12-23)

- New dependency: PyYAML (>=6.0.1), to read `metadata.yaml`.
- `metadata.yaml` in a dataset folder, written by hand, keys aligned on STAC:
  `metadata_version`, `title`, `description`, `license` (required);
  `providers`, `via`, `keywords`, `derived_from` (`theme/category/dataset`),
  `temporal`, `documentation`, `notes`, `download` (reserved for urbandata-fr).
  - `Dataset.metadata()` reads and validates it (`MetadataError`),
    `Dataset.write_metadata_template()` writes one to fill in.
- STAC 1.1, self-contained with relative links, written on demand by
  `Catalog.write_stac(theme=None)`: `collection.json` in each dataset with a
  `metadata.yaml`, `catalog.json` in their themes and at the root.
  `Dataset.collection()` returns the collection without writing it.
  - Filled from the files: assets (up to 100 files, with `file:size`),
    `table:columns` and `table:row_count` from the Parquet footers, spatial
    extent from the GeoParquet bbox (converted to WGS 84 with pyproj when it is
    installed, otherwise the whole world), temporal extent from `temporal` or
    the editions.
- `README.md` generated in each dataset folder from `metadata.yaml` and the
  files: `Dataset.readme()`, `Dataset.write_readme()`,
  `Catalog.write_readmes(theme=None)`. A README not generated by cataloghelpers
  is never overwritten.
- `check()` rules: `metadata-missing`, `metadata` (invalid file, missing
  `derived_from` dataset or `documentation` file), `geoparquet` (a WKB geometry
  column without GeoParquet metadata).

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
