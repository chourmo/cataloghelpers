"""Views of a dataset, and their export to a GeoPackage."""

import datetime as dt
import json
import sqlite3
from contextlib import closing

import provenancehelpers as ph
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cataloghelpers import Catalog, MetadataError, NotFoundError, Zone
from cataloghelpers.styles import style_columns, validate_styles

pyogrio = pytest.importorskip("pyogrio")
shapely = pytest.importorskip("shapely")
gpd = pytest.importorskip("geopandas")

META = """\
metadata_version: 1
title: {title}
description: Test.
license: etalab-2.0
providers: [{{name: Producer}}]
"""
QML = """\
<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis version="4.4.1">
  <fieldConfiguration><field name="unused"/></fieldConfiguration>
  <renderer-v2 type="categorizedSymbol" attr="{attr}"/>
</qgis>
"""


def line(x, y=0.5, length=1.0):
    return shapely.LineString([(x, y, 10), (x + length, y, 12)])


def make_roads(prefix=""):
    """Four roads: in the zone 0-10, across its edge, and outside."""
    return gpd.GeoDataFrame(
        {
            "name": [f"{prefix}in", f"{prefix}across", f"{prefix}far", None],
            "lanes": pa_series([1, None, 2, 3], pa.int16()),
            "widths": pa_series(
                [{"at": [0.0, float("nan")]}, None, {"at": []}, None],
                pa.struct([("at", pa.list_(pa.float64()))]),
            ),
        },
        geometry=[line(1), line(9.5), line(50), line(80)],
        crs=2154,
    )


def pa_series(values, kind):
    import pandas as pd

    return pd.Series(values, dtype=pd.ArrowDtype(kind))


def describe(dataset, extra=""):
    text = META.format(title=dataset.name) + extra
    dataset.metadata_path.write_text(text, encoding="utf-8")


def documented(names, **references):
    """The ``columns`` key: ``insee="reference: commune"``."""
    lines = [
        f"  {n}: {{description: Test, {references.get(n, 'unit: m')}}}" for n in names
    ]
    return "\n".join(["columns:", *lines, ""])


@pytest.fixture
def catalog(tmp_path):
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("Streets")
    cat.create_theme("Areas")
    roads = cat.create_dataset("Streets", "data", "roads")
    for edition in ("2025", "2026"):
        path = roads.path / f"edition={edition}" / "roads.parquet"
        path.parent.mkdir()
        make_roads(f"{edition} ").to_parquet(path, write_covering_bbox=True)
    (roads.path / "_styles").mkdir()
    for name in ("lanes", "name", "gone"):
        path = roads.path / "_styles" / f"{name}.qml"
        path.write_text(QML.format(attr=name), encoding="utf-8")
    describe(
        roads,
        "styles:\n"
        "  lanes: {file: lanes.qml, default: true, description: Lanes}\n"
        "  name: {file: name.qml}\n",
    )

    trips = cat.create_dataset("Streets", "data", "trips")
    table = {
        "start": ["13055", "13203", "13001", None],
        "end": [None, "1", "04001", "13216"],
    }
    pq.write_table(pa.table(table), trips.path / "trips.parquet")
    mixed = "reference: commune_or_arrondissement"
    describe(
        trips,
        documented(table, start=f'{mixed}, reference_edition: "2026"', end=mixed),
    )

    communes = cat.create_dataset("Areas", "data", "communes")
    boxes = [shapely.box(0, 0, 10, 10), shapely.box(10, 0, 40, 10)]
    areas = gpd.GeoDataFrame({"insee": ["13055", "13001"]}, geometry=boxes, crs=2154)
    areas.to_parquet(communes.path / "communes.parquet")
    describe(communes, documented(["insee", "geometry"], insee="reference: commune"))
    return cat


@pytest.fixture
def zone(catalog):
    return catalog.zone("Areas/Data/communes", "insee", "13055")


@pytest.fixture
def roads(catalog):
    return catalog.dataset(ROADS)


@pytest.fixture
def trips(catalog):
    return catalog.dataset(TRIPS)


ROADS, TRIPS = "Streets/Data/roads", "Streets/Data/trips"


def query(path, sql):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(sql).fetchall()


# --- zone ---------------------------------------------------------------------


def test_zone_from_a_dataset(catalog, zone):
    assert zone.geometry.bounds == (0, 0, 10, 10)
    assert zone.codes == {"commune": ("13055",)}
    assert zone.source["values"] == ["13055"]
    assert repr(zone) == "Zone(Polygon [0, 0, 10, 10], EPSG:2154, commune=['13055'])"
    assert zone.buffer(5).geometry.bounds == (-5, -5, 15, 15)
    assert zone.buffer(5).source["margin"] == 5
    communes = catalog.dataset("Areas/Data/communes")
    both = catalog.zone(communes, "insee", ["13055", "13001"])
    assert both.geometry.bounds == (0, 0, 40, 10)


def test_zone_errors(catalog):
    ref = "Areas/Data/communes"
    with pytest.raises(ValueError, match="no row where insee is 99999"):
        catalog.zone(ref, "insee", ["13055", "99999"])
    with pytest.raises(ValueError, match="no column x"):
        catalog.zone(ref, "x", "13055")
    with pytest.raises(ValueError, match="no geometry"):
        catalog.zone(TRIPS, "start", "13055")
    with pytest.raises(ValueError, match="degrees"):
        Zone.from_bounds(5, 43, 6, 44, 4326).buffer(10)
    with pytest.raises(ValueError, match="a list of codes"):
        Zone(shapely.box(0, 0, 1, 1), 2154, codes={"commune": "13055"})
    with pytest.raises(ValueError, match="xmin"):
        Zone.from_bounds(1, 0, 0, 1, 2154)


# --- view ---------------------------------------------------------------------


def test_read(roads, zone):
    view = roads.select(["lanes", "name"], zone=zone)
    assert repr(view) == f"View({ROADS}, 2 columns, edition=2026, {zone!r})"
    table = view.read()
    assert table.column_names == ["lanes", "name", "geometry"]
    gdf = gpd.GeoDataFrame.from_arrow(table)
    assert gdf["name"].tolist() == ["2026 in", "2026 across"]
    assert gdf.crs == 2154
    assert gdf.geometry.iloc[1].equals_exact(line(9.5), 0)  # whole, in 3D


def test_none_does_not_filter(roads):
    """Except for the edition: the most recent one."""
    everything = roads.select(None, edition=None, where=None, zone=None)
    assert everything.columns == ("name", "lanes", "widths", "edition")
    assert (everything.geometry, everything.edition) == ("geometry", "2026")
    assert roads.select(where={"edition": None}).edition == "2026"
    assert len(everything.read()) == 4
    assert roads.select([]).read().column_names == ["geometry"]


def test_editions(roads):
    old = roads.select(["name", "edition"], edition="2025").read()
    assert old["name"][0].as_py() == "2025 in"
    assert set(old["edition"].to_pylist()) == {"2025"}
    assert roads.select(where={"edition": 2025}).edition == "2025"
    with pytest.raises(ValueError, match="two different editions"):
        roads.select(edition="2025", where={"edition": 2026})
    with pytest.raises(ValueError, match="no Parquet file"):
        roads.select(edition="1999")


def test_partitions(catalog):
    dataset = catalog.create_dataset("Streets", "data", "counts")
    for region in ("a", "b"):
        path = dataset.partition_path(region=region) / "0.parquet"
        pq.write_table(pa.table({"n": [1, 2]}), path)
    table = dataset.select().read()
    assert table.to_pydict() == {"n": [1, 2, 1, 2], "region": ["a", "a", "b", "b"]}
    assert len(dataset.select(where={"region": "a"}).read()) == 2
    assert len(dataset.select(where={"region": None}).read()) == 4
    pq.write_table(pa.table({"m": [1]}), dataset.path / "region=b" / "1.parquet")
    with pytest.raises(ValueError, match="region=b/1.parquet are not those of"):
        dataset.select()


def test_select_errors(catalog, roads, trips, zone):
    with pytest.raises(ValueError, match="no column missing"):
        roads.select(["missing"])
    with pytest.raises(ValueError, match="list of names"):
        roads.select("name")
    with pytest.raises(ValueError, match="partition"):
        roads.select(where={"x": 1})
    with pytest.raises(ValueError, match="clip needs"):
        roads.select(clip=True)
    with pytest.raises(ValueError, match="clip needs"):
        trips.select(zone=zone, clip=True)
    with pytest.raises(ValueError, match="only Data"):
        catalog.create_dataset("Streets", "sources", "raw").select()
    empty = catalog.create_dataset("Streets", "data", "photo")
    with pytest.raises(ValueError, match="no Parquet file"):
        empty.select()


def test_clip(roads, zone):
    table = roads.select(zone=zone, clip=True).read()
    assert gpd.GeoDataFrame.from_arrow(table).length.tolist() == [1, 0.5]


def test_clip_drops_what_only_touches(catalog, zone):
    dataset = catalog.create_dataset("Streets", "data", "squares")
    boxes = [shapely.box(8, 8, 12, 12), shapely.box(10, 0, 12, 2)]
    squares = gpd.GeoDataFrame({"id": [1, 2]}, geometry=boxes, crs=2154)
    squares.to_parquet(dataset.path / "squares.parquet")
    assert len(dataset.select(zone=zone).read()) == 2
    cut = gpd.GeoDataFrame.from_arrow(dataset.select(zone=zone, clip=True).read())
    assert (cut["id"].tolist(), cut.area.tolist()) == ([1], [4])


@pytest.mark.parametrize(
    ("level", "codes", "expected"),
    [
        ("commune", ("13055",), [0, 1, 3]),
        ("commune", ("13203",), [1]),
        ("commune", ("01001",), []),
        ("department", ("13",), [0, 1, 2, 3]),
        ("department", ("04",), [2]),
    ],
)
@pytest.mark.filterwarnings("ignore:.*may code some rows")
def test_tables_limited_by_code(trips, level, codes, expected):
    limit = Zone(shapely.box(0, 0, 1, 1), 2154, codes={level: codes})
    rows = trips.select().read().to_pylist()
    assert trips.select(zone=limit).read().to_pylist() == [rows[i] for i in expected]


def test_table_that_cannot_be_limited(trips):
    box = Zone.from_bounds(0, 0, 10, 10, 2154)
    epci = Zone(box.geometry, 2154, codes={"epci": ["200054807"]})
    for limit in (box, epci):
        with pytest.raises(ValueError, match="without zone"):
            trips.select(zone=limit)


# --- communes, arrondissements and other levels -------------------------------

CITY = "Areas/Data/national"
AREAS = documented(
    ["code", "name", "epci", "department", "parts", "geometry", "bbox"],
    code="defines: commune",
    epci="reference: epci",
    department="reference: department",
)


@pytest.fixture
def national(catalog):
    """Four communes in two EPCI; Marseille has two arrondissements."""
    dataset = catalog.create_dataset("Areas", "data", "national")
    boxes = [shapely.box(x, 0, x + 10, 10) for x in (0, 10, 20, 30)]
    parts = [
        {"code": c, "name": n, "geometry": shapely.box(x, 0, x + 5, 10).wkb, "rank": r}
        for c, n, x, r in (("13201", "M1", 0, 1), ("13202", "M2", 5, 2))
    ]
    communes = gpd.GeoDataFrame(
        {
            "code": ["13055", "13001", "84001", "84002"],
            "name": ["Marseille", "Aix", "Althen", "Ansouis"],
            "epci": ["111111111", "111111111", "111111111", "222222222"],
            "department": ["13", "13", "84", "84"],
            "parts": [parts, None, [], None],
        },
        geometry=boxes,
        crs=2154,
    )
    path = dataset.partition_path(edition="2026-01-01") / "communes.parquet"
    communes.to_parquet(path, write_covering_bbox=True)
    describe(dataset, AREAS)
    return dataset


def table_with(catalog, name, reference, codes):
    dataset = catalog.create_dataset("Streets", "data", name)
    pq.write_table(pa.table({"place": codes}), dataset.path / f"{name}.parquet")
    describe(dataset, documented(["place"], place=f"reference: {reference}"))
    return dataset


def test_codes_of_a_zone(catalog, national):
    """A level is known only when it stands for the zone exactly."""
    epci = catalog.zone(CITY, "epci", "111111111")
    communes = ("13001", "13055", "84001")
    assert epci.codes == {"commune": communes, "epci": ("111111111",)}
    assert epci.geometry.bounds == (0, 0, 30, 10)
    department = catalog.zone(CITY, "department", "13")
    assert department.codes == {"commune": ("13001", "13055"), "department": ("13",)}
    assert catalog.zone(CITY, "name", "Ansouis").codes["epci"] == ("222222222",)
    many = Zone(epci.geometry, 2154, codes={"commune": list("abcde")})
    assert repr(many).endswith("commune=5 codes)")


def test_tables_limited_by_epci(catalog, national):
    codes = ["13202", "13055", "84001", "84002", "01001", None]
    trips = table_with(catalog, "t", "commune_or_arrondissement", codes)
    zone = catalog.zone(CITY, "epci", "111111111")
    assert trips.select(zone=zone).read()["place"].to_pylist() == codes[:3]
    # a department is not known from an EPCI
    departments = table_with(catalog, "d", "department", ["13", "84"])
    with pytest.raises(ValueError, match="without zone"):
        departments.select(zone=zone)
    zone = catalog.zone(CITY, "department", "84")
    assert departments.select(zone=zone).read()["place"].to_pylist() == ["84"]


def test_explode(national):
    view = national.select(explode="parts")
    names = ("code", "name", "epci", "department", "edition", "rank")
    assert view.columns == (*names, "parent_code", "parent_name")
    assert "explode=parts" in repr(view)
    gdf = gpd.GeoDataFrame.from_arrow(view.read())
    assert gdf["code"].tolist() == ["13201", "13202", "13001", "84001", "84002"]
    assert gdf["parent_code"].tolist()[:3] == ["13055", "13055", "13001"]
    assert gdf["epci"].tolist()[:2] == ["111111111"] * 2
    assert gdf["rank"].isna().tolist() == [False, False, True, True, True]
    assert gdf.geometry.iloc[1].bounds == (5, 0, 10, 10)
    assert gdf.geometry.iloc[2].bounds == (10, 0, 20, 10)
    assert gdf["edition"].unique().tolist() == ["2026-01-01"]
    few = national.select(["parent_name", "rank"], explode="parts").read()
    assert few.column_names == ["parent_name", "rank", "geometry"]
    # the zone applies to the elements
    zone = Zone.from_bounds(6, 1, 9, 2, 2154)
    inside = national.select(["name"], zone=zone, explode="parts").read()
    assert inside["name"].to_pylist() == ["M2"]
    for name in ("name", "nothing", "geometry"):
        with pytest.raises(ValueError, match="lists of structs"):
            national.select(explode=name)


def test_zone_of_an_arrondissement(catalog, national):
    with pytest.raises(ValueError, match="see explode"):
        catalog.zone(CITY, "code", "13202")
    zone = catalog.zone(CITY, "code", "13202", explode="parts")
    assert zone.geometry.bounds == (5, 0, 10, 10)
    assert zone.codes == {"commune": ("13202",)}

    codes = ["13202", "13055", "13201"]
    only = table_with(catalog, "only", "commune_arrondissement", codes)
    assert only.select(zone=zone).read()["place"].to_pylist() == ["13202"]
    mixed = table_with(catalog, "mixed", "commune_or_arrondissement", codes)
    with pytest.warns(UserWarning, match="not in 13202"):
        assert len(mixed.select(zone=zone).read()) == 1
    whole = table_with(catalog, "whole", "commune", codes)
    with pytest.raises(ValueError, match="without zone"):
        whole.select(zone=zone)


def test_other_edition(catalog, national):
    old = table_with(catalog, "old", "commune, reference_edition: '2019'", ["13001"])
    zone = catalog.zone(CITY, "code", "13001")
    with pytest.warns(UserWarning, match="codes of 2019, the zone those of 2026") as w:
        assert len(old.select(zone=zone).read()) == 1
    assert len(w) == 1


def test_margin_in_meters(catalog):
    """A dataset in degrees needs a projected CRS."""
    dataset = catalog.create_dataset("Areas", "data", "degrees")
    square = gpd.GeoSeries([shapely.box(9e5, 625e4, 9e5 + 100, 625e4 + 100)], crs=2154)
    gdf = gpd.GeoDataFrame({"code": ["a"]}, geometry=square.to_crs(4326))
    gdf.to_parquet(dataset.path / "degrees.parquet")
    with pytest.raises(ValueError, match="give crs"):
        catalog.zone(dataset, "code", "a", margin=10)
    zone = catalog.zone(dataset, "code", "a", margin=10, crs=2154)
    assert zone.geometry.area == pytest.approx(120**2, rel=0.01)


def test_nested_geometries_are_not_exported(catalog, national, tmp_path):
    path = tmp_path / "out.gpkg"
    catalog.export_geopackage(path, {"c": national.select()})
    text = gpd.read_file(path, layer="c")["parts"][0]
    assert json.loads(text)[0] == {"code": "13201", "name": "M1", "rank": 1}


# --- export -------------------------------------------------------------------


def test_export(catalog, roads, trips, zone, tmp_path):
    path = tmp_path / "out.gpkg"
    layers = {
        "roads": roads.select(zone=zone),
        "trips": trips.select(zone=zone),
        "computed": make_roads("computed "),
    }
    rows = catalog.export_geopackage(path, layers)
    assert [(r["layer"], r["rows"]) for r in rows] == [
        ("roads", 2),
        ("trips", 3),
        ("computed", 4),
    ]
    assert (rows[0]["dataset"], rows[0]["edition"]) == (ROADS, "2026")
    assert rows[0]["json_columns"] == ["widths"]
    assert rows[0]["styles"] == ["lanes", "name"]
    assert [r["license"] for r in rows] == ["etalab-2.0", "etalab-2.0", "unknown"]

    written = gpd.read_file(path, layer="roads")
    assert written["name"].tolist() == ["2026 in", "2026 across"]
    assert written["lanes"].isna().tolist() == [False, True]
    assert json.loads(written["widths"][0]) == {"at": [0.0, None]}
    assert written.crs == 2154
    assert written.geometry.iloc[1].equals_exact(line(9.5), 0)
    assert [n for n, _ in pyogrio.list_layers(path)][:3] == [
        "roads",
        "computed",
        "trips",  # GDAL lists the tables without geometry last
    ]
    assert not list(tmp_path.glob(".export-*"))


def test_provenance(catalog, roads, trips, zone, tmp_path):
    path = tmp_path / "out.gpkg"
    views = {"roads": roads.select(zone=zone), "trips": trips.select()}
    catalog.export_geopackage(path, views)
    info = pyogrio.read_info(path, layer="roads")
    block = json.loads(info["dataset_metadata"]["provenance"])
    assert ph.validate(block) == []
    source = {"file": "roads.parquet", "edition": "2026", "dataset": ROADS}
    assert source in block["sources"]
    first, second = block["parameters"]["layers"]
    assert first["zone"]["values"] == ["13055"]
    assert first["columns"] == ["name", "lanes", "widths", "edition"]
    assert first["datasets"][0]["license"] == "etalab-2.0"
    assert first["datasets"][0]["providers"] == [{"name": "Producer"}]
    assert second["zone"] is None


def test_license_of_a_table(catalog, tmp_path):
    """From the datasets named by its provenance block."""
    table = make_roads()
    sources = [ph.source("a.parquet", dataset=ref) for ref in (ROADS, "Not/Data/here")]
    table.attrs["provenance"] = ph.make_provenance("cataloghelpers", sources=sources)
    arrow = ph.attach(pa.table({"a": [1]}), table.attrs["provenance"])
    layers = {"computed": table, "arrow": arrow}
    rows = catalog.export_geopackage(tmp_path / "out.gpkg", layers)
    assert [(r["dataset"], r["license"]) for r in rows] == [(ROADS, "etalab-2.0")] * 2


def test_styles_in_the_table_read_by_qgis(catalog, roads, tmp_path):
    path = tmp_path / "out.gpkg"
    catalog.export_geopackage(path, {"roads": roads.select()})
    rows = query(
        path,
        "SELECT f_table_name, f_geometry_column, styleName, useAsDefault, "
        "description, styleQML FROM layer_styles ORDER BY styleName",
    )
    assert [r[:5] for r in rows] == [
        ("roads", "geom", "lanes", 1, "Lanes"),
        ("roads", "geom", "name", 0, ""),
    ]
    assert rows[0][5] == QML.format(attr="lanes")
    geometry = query(path, "SELECT column_name FROM gpkg_geometry_columns")
    assert geometry == [("geom",)]


def test_choice_of_style(catalog, roads, tmp_path):
    def names(i, style, columns=None):
        rows = catalog.export_geopackage(
            tmp_path / f"{i}.gpkg", {"a": roads.select(columns)}, styles={"a": style}
        )
        return rows[0]["styles"]

    assert names(1, False) == []
    assert names(2, "name", ["name"]) == ["name"]
    with pytest.warns(UserWarning, match="not exported: gone"):
        added = names(3, roads.path / "_styles" / "gone.qml")
    assert added == ["lanes", "name", "gone"]
    with pytest.warns(UserWarning, match="not exported: lanes"):
        names(4, None, ["name"])
    with pytest.raises(ValueError, match="no style 'x'"):
        names(5, "x")
    assert not (tmp_path / "5.gpkg").exists()
    with pytest.raises(ValueError, match="no layer b"):
        path = tmp_path / "6.gpkg"
        catalog.export_geopackage(path, {"a": roads.select()}, styles={"b": "name"})


def test_common_crs(catalog, tmp_path):
    """Layers and a zone in other CRS: same rows, one CRS in the file."""
    moved = make_roads()
    moved.geometry = moved.translate(xoff=900_000, yoff=6_250_000)
    limit = Zone.from_bounds(900_000, 6_250_000, 900_010, 6_250_010, 2154).to_crs(4326)
    layers = {}
    for name, crs in (("a", 2154), ("b", 4326)):
        dataset = catalog.create_dataset("Streets", "data", name)
        moved.to_crs(crs).to_parquet(dataset.path / f"{name}.parquet")
        layers[name] = dataset.select(zone=limit)
    path = tmp_path / "out.gpkg"
    rows = catalog.export_geopackage(path, layers)
    assert [r["rows"] for r in rows] == [2, 2]
    a, b = (gpd.read_file(path, layer=n) for n in "ab")
    assert a.crs == b.crs == 2154
    assert a.geometry.geom_equals_exact(b.geometry, 0.001).all()
    web = tmp_path / "web.gpkg"
    catalog.export_geopackage(web, layers, crs=3857)
    assert gpd.read_file(web, layer="a").crs == 3857


def test_never_replaces_a_file(catalog, roads, tmp_path):
    path, layers = tmp_path / "out.gpkg", {"roads": roads.select()}
    path.write_text("edited")
    with pytest.raises(FileExistsError, match="edited"):
        catalog.export_geopackage(path, layers)
    assert path.read_text() == "edited"
    with pytest.raises(ValueError, match="gpkg"):
        catalog.export_geopackage(tmp_path / "out.shp", layers)
    with pytest.raises(FileNotFoundError):
        catalog.export_geopackage(tmp_path / "no" / "out.gpkg", layers)


# --- content ------------------------------------------------------------------


def test_types(catalog, tmp_path):
    path = tmp_path / "out.gpkg"
    day = dt.datetime(2026, 3, 15, 12, 30)
    table = pa.table(
        {
            "fid": ["a", "b"],
            "code": pa.array(["x", None]).dictionary_encode(),
            "nothing": pa.nulls(2),
            "when": pa.array([day, None], pa.timestamp("us")),
            "hour": pa.array([dt.time(8, 30), None], pa.time64("us")),
            "wait": pa.array([dt.timedelta(minutes=5), None]),
            "big": pa.array([2**40, None], pa.uint64()),
            "tags": pa.array([["é"], None]),
            "yes": pa.array([True, None]),
        }
    )
    rows = catalog.export_geopackage(path, {"t": table})
    assert rows[0]["json_columns"] == ["tags"]
    first, second = query(path, "SELECT * FROM t")
    assert first[1:4] == ("a", "x", None)
    assert first[4].startswith("2026-03-15T12:30:00")
    assert first[5].startswith("08:30:00")
    assert first[6:] == ("0:05:00", 2**40, '["é"]', 1)
    assert second[1:] == ("b",) + (None,) * 8


def test_single_and_multiple_geometries(catalog, tmp_path):
    path = tmp_path / "out.gpkg"
    both = gpd.GeoDataFrame(
        geometry=[line(0), shapely.MultiLineString([line(1), line(3)]), None], crs=2154
    )
    catalog.export_geopackage(path, {"both": both})
    geometry = gpd.read_file(path, layer="both").geometry
    assert geometry.geom_type.tolist()[:2] == ["MultiLineString"] * 2
    assert geometry.isna().tolist() == [False, False, True]
    assert query(path, "SELECT geometry_type_name FROM gpkg_geometry_columns") == [
        ("MULTILINESTRING",)
    ]


def test_geometry_only(catalog, roads, zone, tmp_path):
    path = tmp_path / "out.gpkg"
    layers = {"roads": roads.select([], zone=zone), "none": make_roads()[["geometry"]]}
    rows = catalog.export_geopackage(path, layers, styles={"roads": False})
    assert [r["rows"] for r in rows] == [2, 4]
    assert list(gpd.read_file(path, layer="roads").columns) == ["geometry"]


def test_empty_layer(catalog, roads, tmp_path):
    path = tmp_path / "out.gpkg"
    far = Zone.from_bounds(1000, 1000, 1001, 1001, 2154)
    rows = catalog.export_geopackage(path, {"roads": roads.select(zone=far)})
    assert rows[0]["rows"] == 0
    assert "lanes" in pyogrio.read_info(path, layer="roads")["fields"]


def test_export_errors(catalog, roads, tmp_path):
    path, view = tmp_path / "out.gpkg", roads.select()

    def fails(error, match, layers):
        with pytest.raises(error, match=match):
            catalog.export_geopackage(path, layers)
        assert not path.exists()

    fails(ValueError, "names to views", {})
    fails(ValueError, "names to views", [view])
    fails(ValueError, "Several layers named a", {"a": view, "A": view})
    fails(TypeError, r"dataset.select\(\).*not str", {"a": ROADS})
    fails(TypeError, "not Dataset", {"a": roads})
    fails(ValueError, "no CRS", {"a": make_roads().set_crs(None, allow_override=True)})
    same = pa.table({"A": [1], "a": [1]})
    fails(ValueError, "several columns named a", {"a": same})
    with pytest.raises(NotFoundError):
        catalog.zone("Streets/Data/nothing", "a", "b")


# --- metadata and checks ------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [[], {}, {"a": "a.qml"}, {"a": {}}, {"a": {"file": "a.sld"}}]
    + [{"a": {"file": "../a.qml"}}, {"a": {"file": "a.qml", "default": "yes"}}]
    + [{k: {"file": "a.qml", "default": True} for k in "ab"}],
)
def test_invalid_styles(value):
    assert validate_styles(value)


def test_invalid_metadata_is_refused(catalog, tmp_path):
    describe(catalog.dataset(ROADS), "styles: {a: {file: a.txt}}\n")
    with pytest.raises(MetadataError, match="qml"):
        roads = catalog.dataset(ROADS).select()
        catalog.export_geopackage(tmp_path / "out.gpkg", {"roads": roads})


def test_check(catalog):
    assert [i for i in catalog.check() if i.rule in ("styles", "columns")] == []
    roads = catalog.dataset(ROADS)
    (roads.path / "_styles" / "bad.qml").write_text("<qgis>")
    describe(
        roads,
        "styles:\n"
        "  gone: {file: gone.qml}\n"
        "  none: {file: none.qml}\n"
        "  bad: {file: bad.qml}\n"
        "  lanes: {file: lanes.qml}\n",
    )
    found = {(i.rule, i.message.split(":")[0]) for i in roads.check()}
    assert ("styles", "Style 'gone' uses columns absent from the files") in found
    assert ("styles", "Style 'none' has no file.") in found
    assert ("styles", "'bad.qml' is not a QML style") in found
    assert len([i for i in roads.check() if i.rule == "styles"]) == 3
    raw = catalog.create_dataset("Streets", "sources", "raw")
    (raw.path / "a.csv").write_text("a")
    describe(raw, "styles: {none: {file: none.qml}}\n")
    assert [i.rule for i in raw.check()] == ["styles"]


def test_columns_of_a_style(tmp_path):
    path = tmp_path / "a.qml"
    path.write_text(
        """<qgis><fieldConfiguration><field name="other"/></fieldConfiguration>
        <renderer-v2 attr="&quot;a&quot; + 1"><rules>
        <rule filter="&quot;b&quot; = 'not &quot;this&quot;' AND $length > 2"/></rules>
        <symbol><Option type="Map">
        <Option type="QString" name="expression" value="&quot;c&quot; / 2"/>
        <Option type="QString" name="field" value="d"/>
        <Option type="QString" name="outline_color" value="&quot;no&quot;"/>
        </Option></symbol></renderer-v2>
        <labeling><settings><text-style fieldName="e f" isExpression="0"/>
        </settings></labeling></qgis>""",
        encoding="utf-8",
    )
    assert style_columns(path) == {"a", "b", "c", "d", "e f"}
