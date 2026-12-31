# Columns of identifiers

A code such as `13201` or `BATIMENT0000000012345678` links a table to another
dataset, if everybody knows what it is: which kind of code, of which year, and how
Paris, Lyon and Marseille are coded. This page declares it, and lets the catalog
check it when the data are recorded.

The code blocks of this page run one after the other, in an empty folder.

```python
import pyarrow as pa
import pyarrow.parquet as pq

from cataloghelpers import Catalog

catalog = Catalog("catalog", create=True)
catalog.create_theme("Areas")
catalog.create_theme("Mobility")


def write(dataset, table, columns, path="data.parquet"):
    """Writes a small dataset and its metadata.yaml."""
    pq.write_table(table, dataset.write_path(path, overwrite=True), compression="zstd")
    dataset.metadata_path.write_text(
        f"metadata_version: 1\ntitle: {dataset.name}\ndescription: For this page.\n"
        f"license: etalab-2.0\ncolumns:\n{columns}",
        encoding="utf-8",
    )
```

## The dataset that defines the codes

One dataset describes the communes, with one row for each. The column of their code
has `defines: commune`: this is how the catalog finds it, whatever its name.

```python
communes = catalog.create_dataset("Areas", "data", "communes")
write(
    communes,
    pa.table(
        {
            "code_commune": ["13001", "13055", "13103"],
            "name": ["Aix-en-Provence", "Marseille", "Salon-de-Provence"],
        }
    ),
    "  code_commune: {description: INSEE code, defines: commune}\n"
    "  name: {description: Name of the commune}\n",
    "edition=2026-01-01/communes.parquet",
)
communes.write_snapshot()
```

A null or a repeated code is refused, edition by edition: two editions may have the
same communes.

## The tables that use them

The other tables have `reference`, with the same type, and `reference_edition`, the
year (or date) of the codes. It is a text: keep the quotes.

```python
trips = catalog.create_dataset("Mobility", "data", "trips")
table = pa.table({"start": ["13201", "13001", "13999"], "count": [12, 5, 1]})
COLUMNS = """\
  start: {description: Commune of start, reference: TYPE, reference_edition: "2026"}
  count: {description: Number of trips}
"""
write(trips, table, COLUMNS.replace("TYPE", "commune"))
```

## Paris, Lyon and Marseille

These three communes have municipal arrondissements with their own codes, and each
producer makes its choice. Three types tell them apart:

| Type | Marseille is |
|---|---|
| `commune` | `13055`, never an arrondissement |
| `commune_arrondissement` | `13201` to `13216`, never `13055` |
| `commune_or_arrondissement` | one or the other, depending on the row |

The table above has the wrong one, and `write_snapshot()` refuses it. Nothing is
written: correct the declaration, or the data.

```python
from cataloghelpers import ReferenceCheckError

try:
    trips.write_snapshot()
except ReferenceCheckError as error:
    print(error.problems)
    # ["'start': 1 value(s) that are not of type commune, as '13201',
    #   a municipal arrondissement"]

write(trips, table, COLUMNS.replace("TYPE", "commune_arrondissement"))
```

Prefer a single coding when you write the data: with `commune_or_arrondissement`, a
row coded `13055` cannot be found when an arrondissement is asked for.

## Unknown codes

The format is now right, but no commune has the code `13999`. This is a warning, not
an error: a code may be older than the dataset of communes, or outside its area.

```python
import warnings

with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    snapshot = trips.write_snapshot()
print(caught[0].message)
# 'start' (commune_arrondissement, codes of 2026): 1 of 3 values are not in
# Areas/Data/communes (2026-01-01), as '13999'.
```

`13201` is known: a dataset with Marseille stands for its arrondissements. The codes
are compared with the edition of the year of `reference_edition`, or with the most
recent one if there is none.

The result stays in the manifest, and tells later what was checked, against what:

```python
snapshot.references[0]["unknown"]  # 1
snapshot.references[0]["unknown_examples"]  # ['13999']
snapshot.references[0]["datasets"]
# [{'dataset': 'Areas/Data/communes', 'edition': '2026-01-01'}]
```

## Your own types

The formats of the usual identifiers are known: areas, BD TOPO, BAN, RNB.

```python
from cataloghelpers import REFERENCE_TYPES

for name, known in REFERENCE_TYPES.items():
    print(name, known.description, sep=": ")
```

Any other name works as soon as a dataset defines it. Its format is not checked, but
the unknown values are found:

```python
lines = catalog.create_dataset("Mobility", "data", "lines")
write(
    lines,
    pa.table({"line": ["B1", "M2"]}),
    "  line: {description: Bus or metro line, defines: line}\n",
)
counts = catalog.create_dataset("Mobility", "data", "counts")
write(
    counts,
    pa.table({"line": ["M2"], "passengers": [310]}),
    "  line: {description: Line counted, reference: line}\n"
    "  passengers: {description: Passengers in a day}\n",
)
```

## What `check()` reports

`check()` stays fast: it reads the last snapshot, not the values. It reports an
unknown type, often a typing error, the columns that no snapshot has checked since
they were declared, and the errors accepted with `allow_invalid_references=True`.

```python
[(i.path, i.message) for i in catalog.check()]
# the columns 'line' of the two new datasets are not checked yet
lines.write_snapshot()
counts.write_snapshot()
assert catalog.check() == []
```

## From a library

A library that writes the files declares the same keys in the documentation of its
columns (`attach_columns` of provenancehelpers), without knowing the catalog:

```python
import provenancehelpers as ph

COLUMNS = {
    "building": {
        "description": "Building of the BD TOPO",
        "reference": "batiment_bdtopo",
        "reference_edition": "2026-03-15",
    },
}
table = pa.table({"building": ["BATIMENT0000000012345678"]})
table = ph.attach_columns(table, COLUMNS)
```

A column documented in `metadata.yaml` replaces all the documentation that the file
gives for it: repeat its description when you add a reference by hand.

## Limits

- The fields of a nested column (a struct, a list of structs) cannot be declared. A
  list of codes can.
- The values are read at each snapshot: a few seconds for millions of rows.
- The INSEE codes of foreign countries (`99138`, Monaco) are accepted in the columns
  of communes and not looked for.
- With `iris`, a value such as `13201_IND` (IRIS not known), and with `epci`, `CSZ`
  or `ZZZZZZZZZ` (no EPCI), are accepted and not looked for.
