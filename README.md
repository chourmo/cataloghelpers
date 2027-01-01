# cataloghelpers

Helpers for a simple directory-based data catalog laid out as
`<root>/<theme>/<Sources|Data>/<files>`.

Documentation, with tutorials: <https://chourmo.github.io/cataloghelpers/>

```python
from cataloghelpers import Catalog

cat = Catalog("my_catalog", create=True)
cat.create_theme("roads")
raw = cat.create_dataset("roads", "sources", "counts")
raw.add_file("raw.csv", edition="2026-03")

# where to write a result; the file is written by any library
network = cat.create_dataset("roads", "data", "network")
path = network.write_path("year=2026/roads.parquet")
```

Theme and category names are compared in Unicode NFC and without case, so
`"périmètres"` finds a `Périmètres` folder whatever the normalization of its name
on disk. Folders whose name starts with `.` or `_` are ignored at every level
(themes, datasets, editions, partitions), as pyarrow does: a `_archive` folder
at the root can keep files out of the catalog.

A theme, category folder, dataset or edition missing from the catalog raises
`NotFoundError` (a `LookupError`); an invalid name or argument raises
`ValueError`. Options such as `create`, `overwrite` or `apply` are given by
keyword.

## Datasets

A dataset is a folder of a theme/category, or a single file directly in the
category folder:

```text
<root>/<theme>/Sources/<dataset>/<edition>/<files>   editions: 2026, 2026-09, 2026-03-15
<root>/<theme>/Data/<dataset>/<key>=<value>/<files>  Hive partitions: year=2026/week=3
```

```python
bdtopo = cat.dataset("roads", "sources", "bdtopo")
bdtopo.editions()  # ["2025-03", "2026-03"]
bdtopo.files("*.gpkg", edition=bdtopo.latest_edition())

cat.datasets()  # all the datasets; cat.datasets("roads", "data") for one category
"roads/Data/network" in cat  # True
network = cat.dataset("roads/Data/network")  # a reference, as network.ref
network.partitions()  # [{"year": "2026", "week": "3"}, ...]
network.files(where={"year": 2026})
network.path  # a plain folder, readable by pyarrow, DuckDB or geopandas

cat.inventory()  # one row per dataset and edition, a table in marimo
cat.check()  # layout problems: loose files, formats, names, partitions, schemas
network.check()  # the same, for one dataset
cat.find("*.gpkg")  # files of all themes, without the hidden ones
cat.summary()  # a compact Markdown index of the datasets, for a person or an agent
```

## Metadata

Each dataset folder has a `metadata.yaml`, written by hand (keys aligned on
STAC); `dataset.write_metadata_template()` writes one to fill in:

```yaml
metadata_version: 1
title: BD TOPO D013
description: Topographic database of IGN, department 13.
license: etalab-2.0  # an SPDX identifier, or other
providers:
  - name: IGN
    roles: [producer, licensor]
    url: https://www.ign.fr
via: https://geoservices.ign.fr/bdtopo
derived_from: [Theme/Sources/dataset]  # for a Data dataset
documentation: [documentation.pdf]
```

From these files and the data, cataloghelpers generates a `README.md` per
dataset and a static STAC catalog with relative links:

```python
cat.write_readmes()
cat.write_stac()  # collection.json per dataset, catalog.json per theme and root
```

## Geometry settings

A `catalog.yaml` file at the root of the catalog gives the CRS and precision
expected of the geometries of its Data datasets:

```yaml
metadata_version: 1
geometry:
  crs: EPSG:2154
  precision: 0.01   # grid of the coordinates, in the unit of the CRS: 1 cm
```

A `geometry` key in the `metadata.yaml` of a dataset replaces these values, key
by key (`null` lifts a default). A dataset in another CRS does not inherit the
precision, whose unit is that of the CRS: it gives its own.

cataloghelpers does not write the data: give these values to the code that does.

```python
settings = cat.geometry()          # defaults of the catalog
settings = network.geometry()      # those of a dataset
settings.crs, settings.precision   # ("EPSG:2154", 0.01), None if nothing is expected
```

`check()` reports the GeoParquet files in another CRS (`crs`), and those whose
coordinates are finer than the precision (`precision`). The precision is read
from a sample of the first row group of each file, which needs shapely. Sources,
kept as published, are not checked.

## Partitioning

A Data dataset whose partitions are computed from a column declares it in its
`metadata.yaml`, as Iceberg's partition specs (transforms `identity`, `year`,
`month`, `day`):

```yaml
partitioning:
  year: {column: journey_start_datetime, transform: year}   # year=2026
```

The folders stay the only truth: the declaration documents them, appears in
the README and the STAC collection, and `check()` compares it to the files by
reading only the min/max statistics of their Parquet footers (`partitioning`
rule). `month` and `day` give `2026-03` and `2026-03-15`; a timestamp with a
time zone is taken in UTC. Keys not computed from a column (`edition`, `zone`)
are not declared; a column of an `identity` key may be absent from the files.

## Columns

A column is documented in the metadata of its Parquet field, by the library
that writes the file (`attach_columns` of provenancehelpers), or by hand in the
`columns` key of `metadata.yaml`, which wins column by column (useful for
Sources files and for files written without documentation):

```yaml
columns:
  length: {description: Length of the section, unit: m}
  facility:
    description: Type of cycling facility
    values: {P: Path, L: Lane}   # codes and their labels
    source_column: FACILITY      # name in the source
```

```python
roads.columns()  # {name: {description, unit, values, source_column...}}
print(roads.columns_template())  # the columns key to paste and fill in
```

The README shows the description, the unit and the source column of each
column, and lists the codes; the STAC collection gives the descriptions
(`table:columns`). `check()` reports a documented column absent from the files,
and the undocumented columns of a partly documented Data dataset (`columns`
rule); a dataset without any documentation is not reported.

## Identifiers

Tutorial: [Columns of identifiers](https://chourmo.github.io/cataloghelpers/tutorials/identifiers.html).

A column often identifies something described elsewhere: a commune, a building, an
address. Its documentation gives the type, and the year (or date) of the codes. The
column of the dataset that describes them, one row for each, has `defines`:

```yaml
columns:                    # of a table of trips
  start: {description: Start, reference: commune_arrondissement, reference_edition: "2026"}
---
columns:                    # of the dataset of communes
  code_commune: {description: INSEE code, defines: commune}
```

| Type | Identifier |
|---|---|
| `commune` | INSEE code; Paris, Lyon and Marseille are whole (13055) |
| `commune_arrondissement` | INSEE code, with their municipal arrondissements (13201, never 13055) |
| `commune_or_arrondissement` | both codings in the same column |
| `department`, `region`, `epci`, `iris` | INSEE codes, SIREN of the EPCI |
| `troncon_bdtopo`, `batiment_bdtopo` | cleabs of the BD TOPO, or its digits as an integer |
| `batiment_rnb` | identifier of the RNB |
| `voie_ban`, `adresse_ban` | street, and interoperability key of an address, in the BAN |

Any other name is accepted once a dataset defines it (`defines: tree`).

`write_snapshot()` reads these columns and checks them:

- an identifier with a wrong format, or Paris, Lyon and Marseille coded otherwise
  than declared, is refused (`ReferenceCheckError`), as are a null and a repeated
  value where a type is defined; `allow_invalid_references=True` accepts them;
- identifiers absent from the Data datasets that define their type, in the edition
  of the same year or else the most recent one, give a warning: they may be older, or
  outside the area of these datasets.

The result is kept in the manifest (`snapshot.references`). `check()` doesn't read
the values again: its `references` rule reports an unknown type, a column not
checked by the last snapshot, and invalid values that were accepted. The fields of
nested columns cannot be declared yet.

## Provenance

Data files describe how they were made with the provenance block of
[provenancehelpers](https://github.com/chourmo/provenancehelpers), in the
`provenance` key of their Parquet metadata. cataloghelpers reads it
(`dataset.provenance()`) and adds it to the README and to the STAC collection
(processing extension, `derived_from` links to the source datasets).

## Views and export to QGIS

Tutorial: [Views, zones and export to QGIS](https://chourmo.github.io/cataloghelpers/tutorials/views.html).

A view is the part of a Data dataset to read or to export: columns, edition,
partitions, zone. Nothing but the schemas is read before `read()` or the export.

```python
zone = cat.zone("Areas/Data/communes", "code_commune", "13055", margin=50, crs=2154)
roads = cat.dataset("Roads/Data/network").select(["name", "width"], zone=zone)

roads.read()  # a pyarrow Table; geopandas.GeoDataFrame.from_arrow(roads.read())
cat.export_geopackage("lot.gpkg", {"roads": roads, "limits": limits})
```

- A zone is an entity of a dataset, a rectangle (`Zone.from_bounds`) or any
  shapely geometry (`Zone`). The objects touching it are kept whole, or cut with
  `clip=True`.
- The most recent `edition` partition is read by default. For other conditions
  and joins, use DuckDB or geopandas.
- Only Data datasets are selected: a source is converted first.

`export_geopackage()` writes views, and tables already computed (`limits`, a
GeoDataFrame), to one new GeoPackage:

- All the layers get the CRS of the first one. Nested columns (struct, list) are
  written as JSON text, without their geometries.
- An existing file is never replaced: it may have been edited in QGIS.
- The datasets, their editions, columns and licenses are written in the
  metadata of the file, in a `provenance` block.
- **Access rights are not checked**: whoever exports makes sure that the data can
  be given to the people who will receive the file, and selects the columns.

A table without geometry is limited to the zone by its columns of area codes (the
types `commune…`, `department`, `region`, `epci` and `iris` of the
[identifiers](#identifiers)). A row is kept when one of its columns is in the zone.

- A zone of the commune of Paris, Lyon or Marseille includes its arrondissements.
- A dataset of communes that also has the codes of their EPCI, department and region
  gives zones for all of them: the zone of an EPCI limits any table with a commune
  column, `cat.zone("Areas/Data/communes", "code_epci", "200054807")`.
- A warning tells when the codes are not of the same year as those of the zone, as
  communes merge.

To keep few files, details can be nested in a column (a list of structs), such as
the arrondissements in the dataset of communes. `explode` gives one row per
element, and leaves the other rows as they are:

```python
communes.select(explode="arrondissements")  # 13201... instead of 13055
cat.zone(communes, "code_commune", "13203", explode="arrondissements")
```

The QGIS styles of a dataset are `.qml` files in its `_styles` folder. They are
copied into the GeoPackage, where QGIS finds them; `styles={"roads": "width"}`
chooses another one than the default. `check()` reports a style that uses a
column absent from the files.

```yaml
styles:
  width: {file: width.qml, default: true, description: Width of the street}
```

Zones and exports need pyogrio, shapely and pyproj:
`pixi add pyogrio shapely pyproj`, or `cataloghelpers[export]` with pip.

## Snapshots

After writing the files of a dataset, a snapshot records them in an
append-only manifest (`_manifest/<number>-<id>.json`, as in Iceberg):

```python
network.write_snapshot(tags=["edition-2026"])  # checksum=True adds SHA-256
network.changes()  # files and columns changed since the last snapshot
network.latest_snapshot("edition-2026")
```

A column removed or retyped since the last snapshot is refused unless
`allow_schema_change=True`, and so are wrong [identifiers](#identifiers).

## Retention and space

Old editions of a Sources dataset that can be downloaded again need not stay
in the catalog. Its `metadata.yaml` sets how many editions to keep, beside the
download configuration of [urbandata-fr](https://chourmo.github.io/urbandata-fr/):

```yaml
download: {...}            # required: purge() refuses a dataset without it
retention: {keep: 1}       # the most recent edition is kept
```

A dataset without edition folders, such as a cache of raster tiles downloaded by
area, takes a size limit instead: `purge()` then deletes the files downloaded the
longest ago (oldest modification time) until the others fit.

```yaml
download: {provider: lidarhd}   # how to get the files again
retention: {max_size: 20 GB}    # decimal units: KB, MB, GB, TB, or bytes
```

`purge()` is never run automatically. The files of the catalog, the
documentation, hidden files and unfinished downloads (`.part`, `.raw`, `.tmp`)
are neither counted nor deleted. Reading a file does not change its date: a tile
used every day is still deleted if it was downloaded first. Copying or syncing
the catalog may change the dates.

```python
cat.purge()                # the edition folders and files that would be deleted
cat.purge(apply=True)      # deletes them (Sources only)
dataset.purge(apply=True)  # one dataset
cat.savings()              # where space could be saved, one row per dataset
```

`check()` reports what is purgeable, a retention without download
configuration or in a Data dataset, and `max_size` with editions. `savings()` gives, per dataset, the size of
the editions older than those kept (1 without retention), what `purge()`
deletes, the Data files not in Parquet and the Parquet files not compressed
with ZSTD, and the datasets derived from it: the bytes concerned, not the bytes
saved.

## Zipped sources

Tutorial: [Maintaining the catalog](https://chourmo.github.io/cataloghelpers/tutorials/maintenance.html).

A source is read once in a while, to be converted: it can stay zipped in the
catalog. `compact()` replaces each file by its own archive, in the same folder:
`trips.csv` becomes `trips.csv.zip`, and a shapefile becomes one `.shp.zip`.
Editions do not change, so the download of the next ones goes on as before.

```python
dataset.compact()                             # the files that would be zipped
dataset.compact(edition="2026-10", apply=True)
cat.compact(apply=True)                       # all the Sources
```

Only the formats that are not compressed are zipped: CSV, TSV, JSON, GeoJSON,
GML, KML, GeoPackage, SQLite, shapefile, MapInfo, DBF and text grids (`.asc`,
`.xyz`). A file is deleted once its archive has been read again and compared to it.

`unzipped()` gives the files to read, zipped or not, so the code that converts a
source does not depend on `compact()`. It also looks into the archives downloaded
as they are:

```python
with dataset.unzipped("*.csv", edition="2026-10") as files:
    table = pyarrow.csv.read_csv(files[0])
```

The files are extracted to a temporary folder, deleted at the end of the block.
`files("*.csv")` does not find a zipped file: use `files("*.csv.zip")`, which pandas
and GDAL read as it is. A large GeoPackage is faster to read once extracted: keep
unzipped one that is read every day.

## Default catalog

`Catalog.default()` opens the catalog whose root is given by the
`CATALOGHELPERS_ROOT` environment variable, or else by the `root` key of
`~/.config/cataloghelpers/config.toml`:

```toml
root = "~/Data"
```

The configuration file is the simplest choice for notebooks: applications
started from a desktop (an editor, marimo) may not see the variables set in a
shell profile.

## Install

```bash
pixi add --channel https://prefix.dev/urbandev cataloghelpers
```
