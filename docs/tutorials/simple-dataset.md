# A simple dataset

A file published by an open data portal becomes a documented Parquet dataset,
without writing a library: the source is kept as published in `Sources`, its
Parquet version goes to `Data`, and both are described by a `metadata.yaml`.

The code blocks of this page run one after the other, in an empty folder.

## Open a catalog

A catalog is a folder. `create=True` creates it; without it, a missing root is
an error, so that an unmounted drive is not taken for an empty catalog.

```python
from cataloghelpers import Catalog

catalog = Catalog("catalog", create=True)
catalog.create_theme("Mobility")  # with its Sources and Data folders
```

In your notebooks, `Catalog.default()` opens the catalog set in
`~/.config/cataloghelpers/config.toml` (see the user guide).

## Keep the source

A Sources dataset keeps the files as published, one folder per edition named
by an ISO date: `2026`, `2026-03` or `2026-03-15`.

```python
from pathlib import Path

# a small file for this tutorial; yours comes from a download
Path("counts.csv").write_text(
    "station,day,count\n"
    "A,2026-03-01,120\n"
    "A,2026-03-02,98\n"
    "B,2026-03-01,45\n"
)

source = catalog.create_dataset("Mobility", "sources", "bike_counts")
source.add_file("counts.csv", edition="2026-03")
source.editions()  # ['2026-03']
```

urbandata-fr can download the editions of a dataset directly into the catalog,
from the IGN Géoplateforme or data.gouv.fr: see its tutorial
[Keeping a catalog up to date](https://chourmo.github.io/urbandata-fr/tutorials/catalog.html).

## Describe the source

`write_metadata_template()` writes a `metadata.yaml` to fill in, with all the
keys commented. Here, the file is written directly:

```python
source.metadata_path.write_text(
    """\
metadata_version: 1
title: Bike counts
description: Daily counts of the bike counting stations of the city.
license: etalab-2.0
providers:
  - name: City open data portal
    roles: [producer, licensor]
via: https://example.org/bike-counts
""",
    encoding="utf-8",
)
source.metadata()["title"]  # 'Bike counts', after validation
```

## Convert to Parquet

The Data dataset holds the same table in Parquet. urbandata-fr converts a CSV,
Shapefile or GeoJSON file as close as possible to the source (same columns and
values, types and compression optimized) and records where it comes from:

```{code-block} python
from urbandata_fr import convert

counts = catalog.create_dataset("Mobility", "data", "bike_counts")
(csv,) = source.files("*.csv", edition=source.latest_edition())
convert(csv, counts.write_path("bike_counts.parquet"), edition="2026-03", dataset=source.ref)
```

See [the conversion to Parquet](https://chourmo.github.io/urbandata-fr/#conversion-to-parquet)
of urbandata-fr. Without it, pyarrow does a simple conversion:

```python
import pyarrow.csv as csv
import pyarrow.parquet as pq

counts = catalog.create_dataset("Mobility", "data", "bike_counts")
(path,) = source.files("*.csv", edition=source.latest_edition())
pq.write_table(
    csv.read_csv(path),
    counts.write_path("bike_counts.parquet"),
    compression="zstd",
)
```

`write_path()` gives where to write a file of the dataset, and creates its
folders; the file itself is written by any library.

## Document the Parquet dataset

The `metadata.yaml` of a Data dataset says what it is derived from, and can
document its columns. `columns_template()` lists the columns of the files with
their types, ready to paste and fill in:

```python
print(counts.columns_template())
```

```python
counts.metadata_path.write_text(
    """\
metadata_version: 1
title: Bike counts
description: Daily counts of the bike counting stations, in Parquet.
license: etalab-2.0
derived_from: [Mobility/Sources/bike_counts]
columns:
  station: {description: Identifier of the counting station}
  day: {description: Day of the count}
  count: {description: Number of bikes counted during the day, unit: bike}
""",
    encoding="utf-8",
)
counts.columns()["count"]["unit"]  # 'bike'
```

## Check, then record

`check()` lists the problems of a dataset (or of the whole catalog): files out
of place, formats, names, schemas, metadata, undocumented columns… Fix them
until the list is empty:

```python
assert counts.check() == []
assert source.check() == []
```

The README of each dataset is generated from its `metadata.yaml` and its files;
a snapshot records the files and their schema in an append-only manifest:

```python
counts.write_readme()
counts.write_snapshot(tags=["edition-2026-03"])
counts.latest_snapshot().rows  # 3
```

## The next edition

When a new edition is published, add it to the source, convert it again and
record a new snapshot. `changes()` tells what changed since the last snapshot,
files and columns; a column removed or retyped is refused by
`write_snapshot()` unless `allow_schema_change=True`.

```python
Path("counts.csv").write_text("station,day,count\nA,2026-04-01,131\n")
source.add_file("counts.csv", edition="2026-04")

(path,) = source.files("*.csv", edition=source.latest_edition())
pq.write_table(
    csv.read_csv(path),
    counts.write_path("bike_counts.parquet", overwrite=True),
    compression="zstd",
)
counts.changes()["modified"]  # ['bike_counts.parquet']
counts.write_snapshot(tags=["edition-2026-04"])
```

Old editions of the source can be deleted when they can be downloaded again:
see [Maintaining the catalog](maintenance.md).
