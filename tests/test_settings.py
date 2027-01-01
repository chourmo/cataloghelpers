"""Settings of the catalog (catalog.yaml) and check of the geometries."""

import geopandas as gpd
import pytest
import shapely

from cataloghelpers import Catalog, GeometrySettings, MetadataError

SETTINGS = """\
metadata_version: 1
geometry:
  crs: EPSG:2154
  precision: 0.01
"""
METADATA = """\
metadata_version: 1
title: Roads
description: Roads.
license: other
"""


@pytest.fixture
def catalog(tmp_path):
    catalog = Catalog(tmp_path)
    catalog.create_theme("roads")
    (tmp_path / "catalog.yaml").write_text(SETTINGS, encoding="utf-8")
    return catalog


def network(catalog, extra: str = ""):
    dataset = catalog.create_dataset("roads", "data", "network")
    dataset.metadata_path.write_text(METADATA + extra, encoding="utf-8")
    return dataset


def write(dataset, points, crs, name="network.parquet"):
    geometry = [shapely.Point(p) for p in points]
    data = gpd.GeoDataFrame(geometry=geometry, crs=crs)
    data.to_parquet(dataset.write_path(name, overwrite=True))


def problems(issues) -> list[tuple[str, str]]:
    return [(i.rule, i.message) for i in issues if i.rule != "columns"]


ROUND = [(892000.12, 6247000.5)]
FINE = [(892000.123456, 6247000.5)]


def test_defaults_of_the_catalog(catalog):
    assert catalog.settings()["geometry"]["crs"] == "EPSG:2154"
    assert catalog.geometry() == GeometrySettings("EPSG:2154", 0.01)
    assert network(catalog).geometry() == catalog.geometry()


def test_without_settings_nothing_is_expected(tmp_path):
    catalog = Catalog(tmp_path)
    catalog.create_theme("roads")
    assert catalog.settings() == {}
    assert catalog.geometry() == GeometrySettings(None, None)
    dataset = network(catalog)
    write(dataset, FINE, 3857)
    assert problems(dataset.check()) == []
    assert problems(catalog.check()) == []


@pytest.mark.parametrize(
    "block, expected",
    [
        ("geometry: {precision: 0.1}", ("EPSG:2154", 0.1)),
        ("geometry: {precision: null}", ("EPSG:2154", None)),
        ("geometry: {crs: EPSG:2154}", ("EPSG:2154", 0.01)),
        # the unit of another CRS is not known: no precision inherited
        ("geometry: {crs: EPSG:4326}", ("EPSG:4326", None)),
        ("geometry: {crs: EPSG:4326, precision: 0.001}", ("EPSG:4326", 0.001)),
        ("geometry: {crs: null}", (None, None)),
    ],
)
def test_dataset_replaces_the_defaults(catalog, block, expected):
    assert network(catalog, block + "\n").geometry() == GeometrySettings(*expected)


def test_conforming_files(catalog):
    dataset = network(catalog)
    write(dataset, ROUND, 2154)
    assert problems(catalog.check()) == []


def test_another_crs(catalog):
    dataset = network(catalog)
    write(dataset, [(5.3, 43.2)], 4326)
    ((rule, message),) = problems(catalog.check())
    assert rule == "crs"
    assert message == "Column 'geometry' is in EPSG:4326, not EPSG:2154."
    assert problems(dataset.check()) == [(rule, message)]


def test_longitudes_and_latitudes_are_the_same_crs(catalog):
    dataset = network(catalog, "geometry: {crs: EPSG:4326}\n")
    write(dataset, [(5.3, 43.2)], "OGC:CRS84")
    assert problems(catalog.check()) == []


def test_unknown_crs(catalog):
    write(network(catalog), ROUND, None)
    ((rule, message),) = problems(catalog.check())
    assert rule == "crs" and "an unknown CRS" in message


def test_finer_coordinates(catalog):
    dataset = network(catalog)
    write(dataset, ROUND + FINE, 2154)
    assert problems(catalog.check()) == [
        ("precision", "Column 'geometry' has coordinates finer than 0.01.")
    ]


def test_polygons_and_lines(catalog):
    dataset = network(catalog, "geometry: {precision: 1}\n")
    data = gpd.GeoDataFrame(
        geometry=[shapely.box(892000, 6247000, 892010, 6247010), None], crs=2154
    )
    data.to_parquet(dataset.write_path("network.parquet"))
    assert problems(catalog.check()) == []


def test_sources_are_not_checked(catalog):
    source = catalog.create_dataset("roads", "sources", "raw")
    source.metadata_path.write_text(METADATA, encoding="utf-8")
    data = gpd.GeoDataFrame(geometry=[shapely.Point(5.3, 43.2)], crs=4326)
    data.to_parquet(source.write_path("2026/raw.parquet"))
    assert [i.rule for i in source.check() if i.rule in ("crs", "precision")] == []


@pytest.mark.parametrize(
    "text, message",
    [
        ("geometry: {}\n", "'metadata_version' must be 1"),
        ("metadata_version: 1\nterritory: {}\n", "unknown keys: territory"),
        ("metadata_version: 1\ngeometry: {crs: 2154}\n", "'crs' must be a code"),
        ("metadata_version: 1\ngeometry: {precision: 0}\n", "positive number"),
        ("metadata_version: 1\ngeometry: {srid: 1}\n", "unknown keys srid"),
        ("metadata_version: 1\ngeometry: 2154\n", "must be a mapping"),
    ],
)
def test_invalid_settings(catalog, text, message):
    (catalog.path / "catalog.yaml").write_text(text, encoding="utf-8")
    with pytest.raises(MetadataError, match=message):
        catalog.geometry()
    dataset = network(catalog)
    write(dataset, FINE, 4326)
    for issues in (catalog.check(), dataset.check()):
        (issue,) = [i for i in issues if i.rule != "columns"]
        assert (issue.rule, issue.path) == ("settings", "catalog.yaml")
        assert message.lower() in issue.message.lower()


def test_invalid_geometry_of_a_dataset(catalog):
    dataset = network(catalog, "geometry: {precision: fine}\n")
    write(dataset, ROUND, 2154)
    with pytest.raises(MetadataError, match="positive number"):
        dataset.geometry()
    assert [i.rule for i in dataset.check() if i.rule != "columns"] == ["metadata"]
