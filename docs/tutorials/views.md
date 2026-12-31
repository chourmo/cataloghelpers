# Views, zones and export to QGIS

Taking the streets of one city, a few of their columns, and opening them in QGIS with
the right style: this page does it with a view, a zone and an export. It needs
geopandas and the packages of the exports: `pixi add geopandas pyogrio shapely pyproj`.

The code blocks of this page run one after the other, in an empty folder.

```python
import geopandas as gpd
import shapely

from cataloghelpers import Catalog

catalog = Catalog("catalog", create=True)
catalog.create_theme("Areas")
catalog.create_theme("Streets")


def describe(dataset, text):
    dataset.metadata_path.write_text(
        f"metadata_version: 1\ntitle: {dataset.name}\ndescription: For this page.\n"
        "license: etalab-2.0\n" + text,
        encoding="utf-8",
    )
```

## Three small datasets

The communes, with the code of their EPCI. The arrondissements of Marseille are nested
in its row: one file is enough.

```python
communes = catalog.create_dataset("Areas", "data", "communes")
parts = [
    {"code": "13201", "name": "Marseille 1er", "geometry": shapely.box(0, 0, 500, 1000).wkb},
    {"code": "13202", "name": "Marseille 2e", "geometry": shapely.box(500, 0, 1000, 1000).wkb},
]
gpd.GeoDataFrame(
    {
        "code": ["13055", "13001", "84007"],
        "name": ["Marseille", "Aix-en-Provence", "Avignon"],
        "epci": ["200054807", "200054807", "248400251"],
        "arrondissements": [parts, None, None],
    },
    geometry=[shapely.box(x, 0, x + 1000, 1000) for x in (0, 1000, 5000)],
    crs=2154,
).to_parquet(communes.write_path("edition=2026-01-01/communes.parquet"))
describe(
    communes,
    "columns:\n"
    "  code: {description: INSEE code, defines: commune}\n"
    "  name: {description: Name}\n"
    "  epci: {description: EPCI, reference: epci}\n"
    "  arrondissements: {description: Municipal arrondissements}\n"
    "  geometry: {description: Limits}\n",
)
```

Streets, in two editions, and a table of counts without geometry:

```python
streets = catalog.create_dataset("Streets", "data", "network")
for edition in ("2025", "2026"):
    gpd.GeoDataFrame(
        {"name": ["Long street", "Aix street", "Far street"], "width": [8.5, 6.0, 12.0]},
        geometry=[
            shapely.LineString([(100, 500), (1200, 500)]),
            shapely.LineString([(1300, 200), (1900, 200)]),
            shapely.LineString([(5100, 100), (5900, 100)]),
        ],
        crs=2154,
    ).to_parquet(
        streets.write_path(f"edition={edition}/network.parquet"),
        write_covering_bbox=True,
    )
describe(streets, "")

import pyarrow as pa
import pyarrow.parquet as pq

counts = catalog.create_dataset("Streets", "data", "counts")
pq.write_table(
    pa.table({"commune": ["13201", "13202", "13001", "84007"], "bikes": [40, 25, 60, 30]}),
    counts.write_path("counts.parquet"),
)
describe(
    counts,
    "columns:\n"
    "  commune: {description: Commune, reference: commune_arrondissement}\n"
    "  bikes: {description: Bikes in a day}\n",
)
```

`write_covering_bbox=True` stores the box of each row: only the rows near the zone are
then read, which matters for a large file.

## A view

`select()` says what to read, and reads nothing but the schemas. `read()` gives a
pyarrow Table.

```python
view = streets.select(["name", "width"])
view  # View(Streets/Data/network, 2 columns, edition=2026)
gdf = gpd.GeoDataFrame.from_arrow(view.read())
```

- The most recent edition is read; `edition="2025"` reads another one.
- The geometry is always kept, after the columns chosen.
- `where={"year": 2026}` chooses the other partitions.
- An option left to `None` doesn't filter.
- Only Data datasets are selected. A source can be deleted by `purge()` and
  downloaded again: convert it first.

A view is not a query language: for a condition on the values or a join, use DuckDB or
geopandas on `dataset.files()` or on the table read.

## A zone

A zone is an entity of a dataset, here a commune:

```python
marseille = catalog.zone("Areas/Data/communes", "code", "13055", margin=50)
inside = streets.select(["name"], zone=marseille).read()
inside["name"].to_pylist()  # ['Long street']
```

A street that crosses the limit is kept whole. `clip=True` cuts it at the limit, but
positions along the street would then be wrong.

`margin` is in the unit of the CRS. For a dataset in degrees, give a projected one:
`catalog.zone(..., margin=50, crs=2154)`. A zone can also be a rectangle, or any
geometry:

```python
from cataloghelpers import Zone

Zone.from_bounds(0, 0, 2000, 1000, crs=2154)
Zone(shapely.Point(500, 500).buffer(300), 2154)
```

## A zone for a table without geometry

The counts have no geometry, but their column `commune` is declared as a
[reference](identifiers.md). The zone knows its codes, so the same call works:

```python
counts.select(zone=marseille).read()["bikes"].to_pylist()  # [40, 25]
```

The zone of Marseille includes its arrondissements. The zone of an EPCI knows its
communes, thanks to the dataset of communes:

```python
metropole = catalog.zone("Areas/Data/communes", "epci", "200054807")
metropole.codes  # {'commune': ('13001', '13055'), 'epci': ('200054807',)}
counts.select(zone=metropole).read()["bikes"].to_pylist()  # [40, 25, 60]
```

- The margin has no effect on such a table.
- A zone gives only the codes that stand for it exactly: an EPCI doesn't give its
  department, which has other communes. A table with only a column of departments is
  then refused with an error, rather than limited too widely.
- A rectangle has no codes: it cannot limit a table without geometry.

## Nested arrondissements

`explode` gives one row per element of a nested column. The other communes stay as they
are, and the values of Marseille are kept with the prefix `parent_`:

```python
exploded = communes.select(explode="arrondissements").read()
exploded["code"].to_pylist()  # ['13201', '13202', '13001', '84007']
exploded["parent_name"].to_pylist()[:2]  # ['Marseille', 'Marseille']

second = catalog.zone("Areas/Data/communes", "code", "13202", explode="arrondissements")
counts.select(zone=second).read()["bikes"].to_pylist()  # [25]
```

## QGIS styles

Save a style in QGIS as a `.qml` file (layer properties, Style, Save Style), in the
folder `_styles` of the dataset, and declare it. The style written here is reduced to
the minimum:

```python
styles = streets.path / "_styles"
styles.mkdir()
(styles / "width.qml").write_text(
    '<qgis version="3.40"><renderer-v2 type="graduatedSymbol" attr="width"/></qgis>'
)
describe(
    streets,
    "styles:\n  width: {file: width.qml, default: true, description: Width}\n",
)
```

`check()` reports a style without file, or that uses a column absent from the data.

## Export to a GeoPackage

`export_geopackage()` writes one file with a layer per view. A table computed in the
notebook can be added:

```python
limits = gpd.GeoDataFrame({"name": ["limit"]}, geometry=[marseille.geometry], crs=2154)
layers = catalog.export_geopackage(
    "marseille.gpkg",
    {
        "streets": streets.select(["name", "width"], zone=marseille),
        "counts": counts.select(zone=marseille),
        "limits": limits,
    },
)
layers
```

- QGIS applies the default style; `styles={"streets": "other"}` chooses another one. A
  warning tells when the style uses a column that is not in the view: add it to
  `select()`.
- An existing file is never replaced: it may have been edited in QGIS. Choose another
  name, or delete it yourself.
- All the layers have the CRS of the first one, or `crs=`.
- Nested columns are written as JSON text, without their geometries.
- The datasets, editions, columns and licenses are written in the file, under
  `provenance`.

**Access rights are not checked.** Before you give the file to someone, make sure that
they may receive these data, and select only the columns that they need.
