# Tutorials

Each tutorial builds a small catalog in an empty folder; its code runs as
written (it is tested with the package).

- [A simple dataset](simple-dataset.md): a published file kept in Sources,
  converted to Parquet in Data, documented, checked and recorded, without a
  library of your own.
- [A dataset produced by a library](complex-dataset.md): a partitioned dataset
  written by a library that documents its files (provenance, columns),
  declared partitioning, snapshots and schema changes, reading with pyarrow.
- [Maintaining the catalog](maintenance.md): inventory, checks, purge of old
  editions, space savings, READMEs and STAC.
- [Usage by an AI agent](ai-agents.md): an index of the catalog, conventions
  to give an agent, fixing problems until the checks pass.

Downloading sources and converting them to Parquet are done by
[urbandata-fr](https://github.com/chourmo/urbandata-fr) (documentation in
French): see its sections on the
[IGN Géoplateforme](https://github.com/chourmo/urbandata-fr#produits-de-lign-g%C3%A9oplateforme),
[data.gouv.fr](https://github.com/chourmo/urbandata-fr#jeux-de-donn%C3%A9es-de-datagouvfr),
the [synchronisation with a catalog](https://github.com/chourmo/urbandata-fr#synchronisation-avec-un-catalogue-cataloghelpers)
and the [conversion to Parquet](https://github.com/chourmo/urbandata-fr#conversion-en-parquet).

```{toctree}
:hidden:

simple-dataset
complex-dataset
maintenance
ai-agents
```
