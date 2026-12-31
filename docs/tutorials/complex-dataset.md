# A dataset produced by a library

Complex processing belongs in a library, tested and versioned: the notebook
only gives it the inputs and tells it where to write. This page follows a
dataset of trips, partitioned by month, written by a library that documents
its files itself.

The code blocks of this page run one after the other, in an empty folder.

## The library writes self-describing files

The library does not import cataloghelpers: it writes Parquet files to the
paths it is given. With [provenancehelpers](https://github.com/chourmo/provenancehelpers),
it stores in each file how it was made (the provenance block) and what its
columns mean (field metadata). In a real library, this code is in a module of
the package, and `PRODUCER` is the name of the installed package, whose version
is then recorded.

```python
import pyarrow as pa
import pyarrow.parquet as pq
import provenancehelpers as ph

PRODUCER = "triplib"
FORMAT_VERSION = "1.0"
COLUMNS = {
    "trip_id": {"description": "Identifier of the trip"},
    "start": {"description": "Day the trip started"},
    "distance": {"description": "Distance travelled", "unit": "km"},
    "mode": {
        "description": "Main mode of the trip",
        "values": {"W": "Walk", "B": "Bike", "C": "Car"},
        "source_column": "MODE_PRINC",
    },
}


def write_trips(table: pa.Table, path, provenance: dict) -> None:
    """Writes a table of trips with its provenance and column documentation."""
    table = ph.attach(table, provenance)
    table = ph.attach_columns(table, COLUMNS)
    pq.write_table(table, path, compression="zstd")
```

## The notebook chooses where

The notebook creates the dataset and one partition per month, as Hive folders
`key=value`: `year=2026/month=2026-01`. Partition keys are in English, as
`year` or `week`. Here a small table stands for the result of the processing.

```python
from cataloghelpers import Catalog

catalog = Catalog("catalog", create=True)
catalog.create_theme("Mobility")
trips = catalog.create_dataset("Mobility", "data", "trips")

provenance = ph.make_provenance(
    PRODUCER,
    format_version=FORMAT_VERSION,
    sources=[ph.source("survey_2026.csv", edition="2026", dataset="Mobility/Sources/survey")],
    parameters={"min_distance": 0.1},
)

for month, days in [("2026-01", ["2026-01-05", "2026-01-20"]), ("2026-02", ["2026-02-02"])]:
    table = pa.table(
        {
            "trip_id": pa.array(range(len(days)), pa.int32()),
            "start": pa.array(days).cast(pa.date32()),
            "distance": pa.array([2.5] * len(days)),
            "mode": pa.array(["B"] * len(days)),
        }
    )
    folder = trips.partition_path(year=2026, month=month)
    write_trips(table, folder / "part-0.parquet", provenance)

trips.partitions()  # [{'year': '2026', 'month': '2026-01'}, {'year': '2026', 'month': '2026-02'}]
```

`partition_path()` refuses keys in another order than the existing partitions.
`files()` filters them with `where`:

```python
trips.files("*.parquet", where={"month": "2026-02"})
```

## Declare the partitioning

The folders are the only truth, but the `metadata.yaml` can say how they are
computed from a column, as Iceberg's partition specs (transforms `identity`,
`year`, `month`, `day`). `check()` then compares the folder of each file with
the minimum and maximum of the column in the file footer, without reading the
rows.

```python
trips.metadata_path.write_text(
    """\
metadata_version: 1
title: Trips
description: Trips of the household survey, one row per trip.
license: other
derived_from: [Mobility/Sources/survey]
partitioning:
  year: {column: start, transform: year}
  month: {column: start, transform: month}
""",
    encoding="utf-8",
)
```

`derived_from` refers to a dataset by `theme/category/name`; `check()` reports
a reference to a missing dataset, so the source dataset is created too (with a
file and a `metadata.yaml`, which every dataset folder needs):

```python
survey = catalog.create_dataset("Mobility", "sources", "survey")
survey.new_edition("2026")
(survey.edition_path("2026") / "survey_2026.csv").write_text("MODE_PRINC\nB\n")
survey.metadata_path.write_text(
    "metadata_version: 1\ntitle: Survey\ndescription: Household survey.\nlicense: other\n",
    encoding="utf-8",
)
assert catalog.check() == []
```

## What the files say

The documentation and the provenance are read from the files; the columns
documented in `metadata.yaml` would win column by column.

```python
trips.columns()["mode"]["values"]  # {'W': 'Walk', 'B': 'Bike', 'C': 'Car'}
trips.provenance()["producer"]  # {'name': 'triplib', 'version': None, 'format_version': '1.0'}
print(trips.readme())  # columns, codes, provenance, partitioning
```

## Snapshots and schema changes

A snapshot records the files, their row counts and the schema. Adding a column
is accepted; removing or retyping one is refused unless it is explicitly
allowed, so that the readers of the dataset are not surprised.

```python
from cataloghelpers import SchemaChangeError

trips.write_snapshot(tags=["survey-2026"])

# the files are written again without a column; ParquetFile reads one file,
# without adding the partition values as columns
tables = {path: pq.ParquetFile(path).read() for path in trips.files("*.parquet")}
for path, table in tables.items():
    pq.write_table(table.drop_columns(["distance"]), path)

trips.changes()["schema"]["removed"]  # ['distance']
try:
    trips.write_snapshot()
except SchemaChangeError as error:
    print(error)
```

The change is undone here by writing the files again with the library:

```python
for path, table in tables.items():
    write_trips(table, path, provenance)
trips.changes()["schema"]  # {'added': [], 'removed': [], 'changed': []}
trips.write_snapshot()
[s.number for s in trips.snapshots()]  # [1, 2]
trips.latest_snapshot("survey-2026").number  # 1
```

A snapshot also checks the values of the columns declared as identifiers: see
[Columns of identifiers](identifiers.md).

The schema of a snapshot is read from the first Parquet file; `check()` reports
the files whose schema differs from it (`schema` rule).

## Read the dataset

`dataset.path` is a plain folder of Parquet files. The catalog files
(`metadata.yaml`, `README.md`) sit beside them, so give the list of Parquet
files to pyarrow:

```python
import pyarrow.dataset as pds

data = pds.dataset(
    trips.files("*.parquet"),
    format="parquet",
    partitioning="hive",
    partition_base_dir=str(trips.path),
)
data.to_table(filter=pds.field("month") == "2026-01").num_rows  # 2
```

With DuckDB, a glob on the Parquet files does the same:

```{code-block} python
import duckdb

duckdb.sql(
    f"select month, count(*) from read_parquet('{trips.path}/**/*.parquet', hive_partitioning = true) group by month"
)
```

## Editions of a Data dataset

A Data dataset rebuilt from each edition of its source can keep them side by
side with an `edition` partition key, and read one with
`files(where={"edition": ...})`. The `edition=` argument of `files()` is for the
edition folders of Sources datasets.
