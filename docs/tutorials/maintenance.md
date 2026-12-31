# Maintaining the catalog

A catalog stays useful when its layout is checked, its documentation
regenerated, its old sources purged and the others zipped. This page runs these tasks on a small
catalog built in an empty folder.

```python
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from cataloghelpers import Catalog

catalog = Catalog("catalog", create=True)
catalog.create_theme("Roads")

# a Sources dataset with three editions, and a Data dataset made from it
network = catalog.create_dataset("Roads", "sources", "network")
for edition in ["2025-09", "2026-03", "2026-09"]:
    folder = network.new_edition(edition)
    (folder / "roads.gpkg").write_bytes(b"x" * 1000)

roads = catalog.create_dataset("Roads", "data", "roads")
pq.write_table(pa.table({"id": [1, 2]}), roads.write_path("roads.parquet"))

# and two mistakes
(catalog.theme_path("Roads", "data") / "results v2.csv").write_text("a,b\n")
```

## Inventory

`inventory()` gives one row per dataset, and per edition, as a list of dicts:
a table in marimo, or `pandas.DataFrame(catalog.inventory())`.

```python
for row in catalog.inventory():
    print(row["category"], row["dataset"], row["kind"], row["edition"], row["size"])
```

## Check the layout

`check()` returns the problems found, each with its path, rule and message
(see the rules in the API reference). It reads the Parquet footers, never the
rows.

```python
for issue in catalog.check():
    print(issue.path, issue.rule, issue.message, sep=" | ")
```

Here, the CSV file is a loose file in a Data folder (move it into a dataset,
and convert it to Parquet), and the two datasets have no `metadata.yaml`.
Files and folders starting with `_` or `.` are ignored everywhere: an
`_archive` folder keeps files out of the catalog without deleting them.

```python
archive = catalog.theme_path("Roads") / "_archive"
archive.mkdir()
(catalog.theme_path("Roads", "data") / "results v2.csv").rename(archive / "results v2.csv")

network.metadata_path.write_text(
    """\
metadata_version: 1
title: Road network
description: Road network of the region, as published.
license: etalab-2.0
""",
    encoding="utf-8",
)
roads.metadata_path.write_text(
    """\
metadata_version: 1
title: Roads
description: Roads, in Parquet.
license: etalab-2.0
derived_from: [Roads/Sources/network]
""",
    encoding="utf-8",
)
assert catalog.check() == []
```

The values of the [columns of identifiers](identifiers.md) are an exception to this
rule only when a snapshot is written: `check()` then reads its result (`references`
rule).

## Purge old editions

A Sources dataset that can be downloaded again does not need to keep all its
editions. Its `metadata.yaml` sets how many to keep, beside the `download`
configuration used by urbandata-fr's `sync` (see its
[synchronisation with a catalog](https://chourmo.github.io/urbandata-fr/#synchronisation-with-a-cataloghelpers-catalog)).
Without a `download` configuration, `purge()` refuses to delete
anything.

```python
with network.metadata_path.open("a") as f:
    f.write(
        "download:\n"
        "  provider: geoplateforme\n"
        "  search: {product: BDTOPO, zone: R93, format: GPKG, title: TOUSTHEMES}\n"
    )
    f.write("retention: {keep: 1}\n")

[issue.rule for issue in catalog.check()]  # ['purgeable', 'purgeable']
catalog.purge()  # the edition folders that would be deleted, nothing deleted
```

```python
deleted = catalog.purge(apply=True)
network.editions()  # ['2026-09']
```

## Zip the sources

A source kept in the catalog is only read to be converted. `compact()` replaces
each file by a zip archive, and like `purge()` it only lists the files without
`apply=True`:

```python
[file.name for file in network.compact()]  # ['roads.gpkg']
network.compact(apply=True)
[file.name for file in network.files()]  # ['metadata.yaml', 'roads.gpkg.zip']
```

Read a source with `unzipped()`: the same code works whether the files are zipped
or not. They are extracted to a temporary folder, for the time of the block.

```python
with network.unzipped("*.gpkg") as files:
    print(files[0].name, files[0].stat().st_size)  # roads.gpkg 1000
```

The archives are compared to the files before these are deleted, and the date is
kept. If the dataset has snapshots, write a new one: the names have changed. On a
synchronised folder such as OneDrive, a file kept online only is downloaded to be
zipped, and the archive is sent again.

## Where space could be saved

`savings()` lists, per dataset, the bytes concerned by old editions, Data files
not in Parquet and Parquet files not compressed with ZSTD, and the datasets
derived from it, largest first:

```python
for row in catalog.savings():
    print(row["dataset"], row["possible"], row["not_zstd"], row["used_by"])
```

The `roads.parquet` file above was written with pyarrow's default compression
(Snappy): writing it again with `compression="zstd"` makes it smaller.

## Regenerate the documentation

READMEs and STAC files are generated from the `metadata.yaml` files and the
data, so regenerate them after a change. A README not written by cataloghelpers
is never overwritten.

```python
catalog.write_readmes()
catalog.write_stac(description="Data catalog of the team.")
(catalog.path / "catalog.json").exists()  # True: a static STAC catalog
```

The STAC catalog has relative links: the catalog folder can be copied or moved
as it is, and browsed with STAC tools.

## A routine

A maintenance notebook can run, from time to time:

1. the download of the new editions (urbandata-fr `sync`), then the notebooks
   that convert or process them, each ending with `write_snapshot()`;
2. `check()`, until the list is empty or only holds accepted problems;
3. `purge()` without `apply` to review, then with `apply=True`;
4. `compact()`, in the same way, to zip the new editions;
5. `write_readmes()`, `write_stac()` and `summary()` (see
   [Usage by an AI agent](ai-agents.md)).
