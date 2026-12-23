"""Retention of Sources editions (purge) and possible space savings."""

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cataloghelpers import Catalog
from cataloghelpers.metadata import validate_metadata

META = """\
metadata_version: 1
title: Source
description: A source.
license: etalab-2.0
"""
EDITIONS = ["2024-03-15", "2025-03-15", "2026-03-15"]


def write_meta(dataset, extra=""):
    (dataset.path / "metadata.yaml").write_text(META + extra, encoding="utf-8")


@pytest.fixture
def catalog(tmp_path):
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("BDTOPO")
    src = cat.create_dataset("BDTOPO", "sources", "bdtopo")
    for i, edition in enumerate(EDITIONS):
        (src.new_edition(edition) / "data.gpkg").write_bytes(b"x" * 100 * (i + 1))
    (src.path / "_docs").mkdir()
    (src.path / "_docs" / "doc.pdf").write_bytes(b"d" * 7)
    write_meta(src, "download: {provider: geoplateforme}\nretention: {keep: 1}\n")
    return cat


def source(cat):
    return cat.dataset("BDTOPO", "sources", "bdtopo")


@pytest.mark.parametrize(
    "retention, ok",
    [
        ({"keep": 1}, True),
        ({"keep": 3}, True),
        ({"keep": 0}, False),
        ({"keep": True}, False),
        ({"keep": "1"}, False),
        ({"keep": 1, "days": 30}, False),
        (2, False),
    ],
)
def test_validate_retention(retention, ok):
    data = {
        "metadata_version": 1,
        "title": "t",
        "description": "d",
        "license": "other",
        "retention": retention,
    }
    assert (validate_metadata(data) == []) is ok


def test_purge_is_a_dry_run_by_default(catalog):
    ds = source(catalog)
    folders = ds.purge()
    assert [f.name for f in folders] == EDITIONS[:2]
    assert ds.editions() == EDITIONS


def test_purge_apply_keeps_the_latest(catalog):
    ds = source(catalog)
    ds.purge(apply=True)
    assert ds.editions() == EDITIONS[2:]
    assert (ds.path / "_docs" / "doc.pdf").exists()  # only editions are deleted


def test_purge_keep_more_than_editions(catalog):
    ds = source(catalog)
    write_meta(ds, "download: {provider: x}\nretention: {keep: 5}\n")
    assert ds.purge(apply=True) == [] and ds.editions() == EDITIONS


def test_purge_needs_download(catalog):
    ds = source(catalog)
    for extra in ["retention: {keep: 1}\n", "download: {}\nretention: {keep: 1}\n"]:
        write_meta(ds, extra)
        with pytest.raises(ValueError, match="download"):
            ds.purge()
    assert ds.editions() == EDITIONS


def test_purge_needs_retention(catalog):
    ds = source(catalog)
    write_meta(ds, "download: {provider: x}\n")
    with pytest.raises(ValueError, match="no retention"):
        ds.purge()
    assert ds.purgeable() == []


def test_purge_only_sources(catalog):
    data = catalog.create_dataset("BDTOPO", "data", "roads")
    write_meta(data, "download: {provider: x}\nretention: {keep: 1}\n")
    with pytest.raises(ValueError, match="Sources"):
        data.purge()


def test_catalog_purge_skips_datasets_without_configuration(catalog):
    other = catalog.create_dataset("BDTOPO", "sources", "other")
    other.new_edition("2020")
    other.new_edition("2021")
    write_meta(other, "retention: {keep: 1}\n")  # no download configuration
    assert [f.name for f in catalog.purge()] == EDITIONS[:2]
    catalog.purge(apply=True)
    assert source(catalog).editions() == EDITIONS[2:]
    assert other.editions() == ["2020", "2021"]


def test_check_rules(catalog):
    data = catalog.create_dataset("BDTOPO", "data", "roads")
    write_meta(data, "retention: {keep: 1}\n")
    other = catalog.create_dataset("BDTOPO", "sources", "other")
    other.new_edition("2020")
    write_meta(other, "retention: {keep: 1}\n")
    issues = {(i.rule, i.path) for i in catalog.check()}
    assert ("purgeable", "BDTOPO/Sources/bdtopo/2024-03-15") in issues
    assert ("purgeable", "BDTOPO/Sources/bdtopo/2026-03-15") not in issues
    assert ("retention", "BDTOPO/Data/roads/metadata.yaml") in issues
    assert ("retention", "BDTOPO/Sources/other/metadata.yaml") in issues


def test_savings(catalog):
    src = source(catalog)
    write_meta(src, "download: {provider: x}\n")  # no retention: keep 1 assumed
    data = catalog.create_dataset("BDTOPO", "data", "roads")
    write_meta(data, "derived_from: [bdtopo/Sources/BDTOPO]\n")
    table = pa.table({"a": list(range(100))})
    pq.write_table(table, data.path / "zstd.parquet", compression="zstd")
    pq.write_table(table, data.path / "snappy.parquet", compression="snappy")
    (data.path / "roads.csv").write_bytes(b"c" * 50)
    (data.path / "_old.csv").write_bytes(b"h" * 1000)  # ignored

    rows = {r["dataset"]: r for r in catalog.savings()}
    s, d = rows["bdtopo"], rows["roads"]
    assert s["old_editions"] == 300 and s["purgeable"] == 0 and s["downloadable"]
    assert s["used_by"] == ["BDTOPO/Data/roads"]
    assert s["size"] == 600 + 7 + (src.path / "metadata.yaml").stat().st_size
    assert d["not_parquet"] == 50
    assert d["not_zstd"] == (data.path / "snappy.parquet").stat().st_size
    assert d["possible"] == d["not_parquet"] + d["not_zstd"]
    assert list(rows) == sorted(rows, key=lambda n: -rows[n]["possible"])


def test_savings_purgeable_and_filter(catalog):
    catalog.create_theme("Other")
    rows = catalog.savings("BDTOPO")
    assert [r["dataset"] for r in rows] == ["bdtopo"]
    assert rows[0]["purgeable"] == rows[0]["old_editions"] == 300
    source(catalog).purge(apply=True)
    assert catalog.savings() == []
