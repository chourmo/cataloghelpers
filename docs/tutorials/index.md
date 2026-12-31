# Tutorials

Each tutorial builds a small catalog in an empty folder; its code runs as
written (it is tested with the package).

- [A simple dataset](simple-dataset.md): a published file kept in Sources,
  converted to Parquet in Data, documented, checked and recorded, without a
  library of your own.
- [A dataset produced by a library](complex-dataset.md): a partitioned dataset
  written by a library that documents its files (provenance, columns),
  declared partitioning, snapshots and schema changes, reading with pyarrow.
- [Columns of identifiers](identifiers.md): communes, arrondissements, buildings,
  addresses; declaring what a code is, and checking it at each snapshot.
- [Views, zones and export to QGIS](views.md): reading a part of a dataset for a
  commune or an EPCI, nested arrondissements, styles, GeoPackage.
- [Maintaining the catalog](maintenance.md): inventory, checks, purge of old
  editions, space savings, READMEs and STAC.
- [Usage by an AI agent](ai-agents.md): an index of the catalog, conventions
  to give an agent, fixing problems until the checks pass.

Downloading sources and converting them to Parquet are done by
[urbandata-fr](https://chourmo.github.io/urbandata-fr/): see its sections on the
[IGN Géoplateforme](https://chourmo.github.io/urbandata-fr/#ign-products-geoplateforme),
[data.gouv.fr](https://chourmo.github.io/urbandata-fr/#datasets-of-data-gouv-fr),
the [synchronisation with a catalog](https://chourmo.github.io/urbandata-fr/#synchronisation-with-a-cataloghelpers-catalog)
and the [conversion to Parquet](https://chourmo.github.io/urbandata-fr/#conversion-to-parquet), and its tutorials
[Downloading from data.gouv.fr](https://chourmo.github.io/urbandata-fr/tutorials/datagouv.html) and
[Keeping a catalog up to date](https://chourmo.github.io/urbandata-fr/tutorials/catalog.html).

```{toctree}
:hidden:

simple-dataset
complex-dataset
identifiers
views
maintenance
ai-agents
```
