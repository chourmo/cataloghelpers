# Usage by an AI agent

A coding agent that runs Python beside your files can find, read and create
datasets with cataloghelpers. Two features of the catalog help it:

- the files describe themselves: titles, descriptions, notes, columns and
  provenance are read from `metadata.yaml` and from the Parquet footers, so an
  agent learns what a dataset holds without reading its rows;
- the checks return lists of problems (`check()`, and `validate` in
  provenancehelpers), which an agent can fix until the list is empty.

The code blocks of this page run one after the other, in an empty folder.

```python
import pyarrow as pa
import pyarrow.parquet as pq

from cataloghelpers import Catalog

catalog = Catalog("catalog", create=True)
catalog.create_theme("Housing")
prices = catalog.create_dataset("Housing", "data", "prices")
pq.write_table(
    pa.table({"commune": ["13001", "13055"], "price_m2": [3100.0, 4200.0]}),
    prices.write_path("prices.parquet"),
    compression="zstd",
)
prices.metadata_path.write_text(
    """\
metadata_version: 1
title: Housing prices
description: Median price of the flats sold, by commune. Sales of 2025.
license: etalab-2.0
notes: Communes with fewer than 10 sales have no price.
""",
    encoding="utf-8",
)
```

## An index to read in one go

`summary()` gives a compact Markdown index of the datasets: reference, title,
first sentence of the description, layout, size, columns and notes. An agent
reads it once instead of browsing the folders; write it where the agent looks,
and regenerate it with the READMEs.

```python
from pathlib import Path

Path("catalog/SUMMARY.md").write_text(catalog.summary(), encoding="utf-8")
print(catalog.summary("Housing"))  # one theme, for a large catalog
```

The summary and the READMEs hold no rows, but they name the datasets and their
columns: decide what you share with a model hosted elsewhere, as for the data.

## Read a dataset

The reference of the summary opens the dataset; its documentation is then a
few calls away:

```python
dataset = catalog.dataset("Housing/Data/prices")
dataset.metadata()["notes"]  # the traps to know before using the data
dataset.columns()  # documented columns (description, unit…), none yet
dataset.provenance()  # how the files were made, None here
dataset.files("*.parquet")
```

## Conventions to give the agent

An agent creates correct datasets when it is told the conventions once, in the
instructions it reads at the start of a session (an instructions file of the
project, or a reusable skill, depending on the agent). For example:

```text
Data catalog conventions (cataloghelpers):
- Open the catalog with Catalog.default(); read SUMMARY.md at its root first.
- Sources keep the files as published, one folder per edition named by an ISO
  date (2026, 2026-09, 2026-03-15); Data holds Parquet files only (ZSTD).
- Every dataset folder has a metadata.yaml (write_metadata_template());
  a Data dataset lists derived_from and documents its columns
  (columns_template() gives the key to fill in).
- A column of codes says what they are: reference and reference_edition, or
  defines in the dataset that describes them (types: REFERENCE_TYPES). Never
  use allow_invalid_references=True without asking: correct the declaration.
- Read a part of a dataset with Dataset.select() and Catalog.zone(); never
  replace a GeoPackage, it may have been edited in QGIS.
- Complex processing goes in a library; the notebook gives it the paths
  (Dataset.write_path(), partition_path()).
- Files written by code carry a provenance block (provenancehelpers).
- After writing files: write_snapshot(), then check() until it returns [].
- Never delete files: purge() without apply=True, and ask before applying.
```

## Fix until the list is empty

Here the dataset is documented in part: `check()` asks for the other columns.

```python
with prices.metadata_path.open("a") as f:
    f.write("columns:\n  price_m2: {description: Median price, unit: EUR/m2}\n")

[(issue.rule, issue.message) for issue in prices.check()]
```

`columns_template()` gives the `columns` key with the documented columns and
an empty description for the others: the agent, or you, fills it in and
replaces the key.

```python
print(prices.columns_template())

text = prices.metadata_path.read_text(encoding="utf-8")
text = text[: text.index("columns:")] + (
    "columns:\n"
    "  commune: {description: INSEE code, reference: commune, reference_edition: '2025'}\n"
    "  price_m2: {description: Median price, unit: EUR/m2}\n"
)
prices.metadata_path.write_text(text, encoding="utf-8")
[issue.message for issue in prices.check()]  # the codes are not checked yet
prices.write_snapshot()  # checks them
assert prices.check() == []
```

## Limits

- Wrong metadata makes an agent wrong with confidence: review the descriptions
  an agent writes before relying on them.
- A large catalog fills the context of the agent: give it the summary of one
  theme, or the README of one dataset.
- The agent runs code on your files: the reading methods (`summary()`,
  `columns()`, `check()`…) are harmless, the writing ones (`write_*`,
  `purge(apply=True)`) deserve a review.
