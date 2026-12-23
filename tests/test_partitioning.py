"""Declared partitioning (metadata.yaml) checked against the Parquet statistics."""

import datetime as dt

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cataloghelpers import Catalog
from cataloghelpers.metadata import validate_metadata
from cataloghelpers.partitioning import partitioning, transform

META = """\
metadata_version: 1
title: Trips
description: Trips.
license: etalab-2.0
"""
PARTITIONING = """\
partitioning:
  year: {column: start, transform: year}
"""


def ts(*args):
    return dt.datetime(*args)


def write(path, **columns):
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table(columns), path)


def write_meta(dataset, extra=PARTITIONING):
    (dataset.path / "metadata.yaml").write_text(META + extra, encoding="utf-8")


@pytest.fixture
def catalog(tmp_path):
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("Covoiturage")
    ds = cat.create_dataset("Covoiturage", "data", "trips")
    for year in (2024, 2025):
        write(
            ds.partition_path(year=year) / f"{year}-01.parquet",
            start=[ts(year, 1, 1), ts(year, 1, 31, 23)],
            n=[1, 2],
        )
    write_meta(ds)
    return cat


def issues(cat, rule="partitioning"):
    return [(i.path, i.message) for i in cat.check() if i.rule == rule]


def trips(cat):
    return cat.dataset("Covoiturage", "data", "trips")


# --- validation -------------------------------------------------------------


@pytest.mark.parametrize(
    "value, ok",
    [
        ({"year": {"column": "start", "transform": "year"}}, True),
        ({"zone": {"column": "zone"}}, True),
        ({"day": {"column": "d", "transform": "day"}, "z": {"column": "z"}}, True),
        ({"year": {"column": "start", "transform": "week"}}, False),
        ({"year": {"transform": "year"}}, False),
        ({"year": {"column": ""}}, False),
        ({"year": {"column": "start", "other": 1}}, False),
        ({"bad key": {"column": "start"}}, False),
        ({"year": "start"}, False),
        ({}, False),
        (["year"], False),
    ],
)
def test_validate_partitioning(value, ok):
    data = {
        "metadata_version": 1,
        "title": "t",
        "description": "d",
        "license": "other",
        "partitioning": value,
    }
    assert (validate_metadata(data) == []) is ok


def test_partitioning_defaults_to_identity():
    data = {"partitioning": {"zone": {"column": "zone"}}}
    assert partitioning(data) == {"zone": ("zone", "identity")}
    assert partitioning(None) == {}


# --- transforms -------------------------------------------------------------


@pytest.mark.parametrize(
    "value, name, expected",
    [
        (ts(2026, 3, 15, 10), "year", "2026"),
        (ts(2026, 3, 15, 10), "month", "2026-03"),
        (ts(2026, 3, 15, 10), "day", "2026-03-15"),
        (dt.date(2026, 3, 15), "month", "2026-03"),
        ("2026-03-15T10:00", "day", "2026-03-15"),
        ("2026-03", "month", "2026-03"),
        ("2026", "month", None),
        ("mars 2026", "year", None),
        (2026, "year", None),
        (2026, "identity", "2026"),
        ("R93", "identity", "R93"),
        (True, "identity", "true"),
        # a time zone is converted to UTC, as Iceberg
        (
            dt.datetime(2026, 1, 1, 0, 30, tzinfo=dt.timezone(dt.timedelta(hours=1))),
            "year",
            "2025",
        ),
    ],
)
def test_transform(value, name, expected):
    assert transform(value, name) == expected


# --- check ------------------------------------------------------------------


def test_check_clean(catalog):
    assert issues(catalog) == []


def test_check_value_in_wrong_folder(catalog):
    write(
        trips(catalog).path / "year=2025" / "2025-02.parquet",
        start=[ts(2024, 12, 31, 23), ts(2025, 2, 1)],
        n=[1, 2],
    )
    found = issues(catalog)
    assert len(found) == 1
    path, message = found[0]
    assert path.endswith("year=2025/2025-02.parquet")
    assert "start" in message and "year=2025" in message


def test_check_across_row_groups(catalog):
    path = trips(catalog).path / "year=2025" / "2025-02.parquet"
    table = pa.table({"start": [ts(2025, 2, 1), ts(2026, 1, 1)], "n": [1, 2]})
    pq.write_table(table, path, row_group_size=1)
    assert len(issues(catalog)) == 1


def test_check_undeclared_folder_key(catalog):
    write_meta(
        trips(catalog), "partitioning:\n  month: {column: start, transform: month}\n"
    )
    assert issues(catalog) == [
        (
            "Covoiturage/Data/trips/metadata.yaml",
            "Declared partition 'month' is not a partition folder.",
        )
    ]


def test_check_missing_column(catalog):
    write(trips(catalog).path / "year=2025" / "2025-02.parquet", n=[1])
    found = issues(catalog)
    assert [m for _, m in found] == ["Column 'start' of partition 'year' is missing."]


def test_check_identity_column_may_be_absent(catalog):
    ds = catalog.create_dataset("Covoiturage", "data", "zones")
    write(ds.partition_path(zone="R93") / "a.parquet", n=[1])
    write(ds.partition_path(zone="R11") / "a.parquet", n=[1], zone=["R93"])
    write_meta(ds, "partitioning:\n  zone: {column: zone}\n")
    found = issues(catalog)
    assert len(found) == 1
    assert found[0][0].endswith("zone=R11/a.parquet")


def test_check_transform_not_applicable(catalog):
    ds = catalog.create_dataset("Covoiturage", "data", "codes")
    write(ds.partition_path(year=2026) / "a.parquet", start=[2026, 2026])
    write_meta(ds)
    assert [m for _, m in issues(catalog)] == [
        "Transform 'year' does not apply to column 'start' (int values)."
    ]


def test_check_null_column_not_checked(catalog):
    write(
        trips(catalog).path / "year=2025" / "2025-02.parquet",
        start=pa.array([None, None], pa.timestamp("us")),
        n=[1, 2],
    )
    assert issues(catalog) == []


def test_check_other_keys_ignored(catalog):
    ds = catalog.create_dataset("Covoiturage", "data", "nested")
    write(
        ds.partition_path(edition="2026-03-15", year=2026) / "a.parquet",
        start=[ts(2026, 5, 1)],
    )
    write_meta(ds)
    assert issues(catalog) == []


def test_check_sources(catalog):
    src = catalog.create_dataset("Covoiturage", "sources", "csv")
    (src.new_edition("2026-03") / "a.csv").write_text("x\n1\n")
    write_meta(src)
    assert issues(catalog) == [
        (
            "Covoiturage/Sources/csv/metadata.yaml",
            "Partitioning applies to Data datasets only.",
        )
    ]


def test_check_invalid_partitioning_is_a_metadata_issue(catalog):
    write_meta(
        trips(catalog), "partitioning:\n  year: {column: start, transform: week}\n"
    )
    assert issues(catalog) == []
    assert len(issues(catalog, "metadata")) == 1


# --- readme and STAC ----------------------------------------------------------


def test_readme_and_collection(catalog):
    ds = trips(catalog)
    assert "| Partitions | 2 (year = year(`start`)) |" in ds.readme()
    assert ds.collection()["cataloghelpers:partitioning"] == {
        "year": {"column": "start", "transform": "year"}
    }
