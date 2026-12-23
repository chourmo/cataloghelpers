"""Documentation of the columns: field metadata and metadata.yaml."""

import provenancehelpers as ph
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from cataloghelpers import Catalog, MetadataError
from cataloghelpers.metadata import TEMPLATE, validate_metadata

META = """\
metadata_version: 1
title: Roads
description: Roads.
license: etalab-2.0
"""
FILE_COLUMNS = {
    "length": {"description": "Length from the file", "unit": "km"},
    "facility": {
        "description": "Type of cycling facility",
        "values": {"P": "Path", "L": "Lane"},
        "source_column": "FACILITY",
    },
}


def write(path, columns=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.table({"length": [1.5], "facility": ["P"], "name": ["a | b"]})
    if columns:
        table = ph.attach_columns(table, columns)
    pq.write_table(table, path)


def write_meta(dataset, extra=""):
    (dataset.path / "metadata.yaml").write_text(META + extra, encoding="utf-8")


@pytest.fixture
def catalog(tmp_path):
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("Voirie")
    ds = cat.create_dataset("Voirie", "data", "roads")
    write(ds.path / "roads.parquet", FILE_COLUMNS)
    write_meta(ds)
    return cat


def roads(cat):
    return cat.dataset("Voirie", "data", "roads")


def issues(cat):
    return [(i.path, i.message) for i in cat.check() if i.rule == "columns"]


def test_metadata_columns_validated():
    meta = yaml.safe_load(META)
    assert validate_metadata({**meta, "columns": {"a": {"description": "x"}}}) == []
    problems = validate_metadata({**meta, "columns": {"a": {"unit": "m"}}})
    assert problems == ["column 'a': 'description' must be a non-empty text"]


def test_template_is_valid_once_uncommented():
    text = "\n".join(
        line[2:]
        if line.startswith("# ") and not line.startswith("# Metadata")
        else line
        for line in TEMPLATE.splitlines()
    )
    data = yaml.safe_load(text)
    data.pop("download")
    assert validate_metadata(data) == []
    assert data["columns"]["facility"]["values"] == {"P": "Path", "L": "Lane"}


def test_columns_from_files(catalog):
    assert roads(catalog).columns() == FILE_COLUMNS


def test_metadata_wins_column_by_column(catalog):
    ds = roads(catalog)
    write_meta(
        ds,
        "columns:\n"
        "  length: {description: Length of the section, unit: m}\n"
        "  name: {description: Name}\n"
        "  extra: {description: Not in the files}\n",
    )
    assert ds.columns() == {
        "length": {"description": "Length of the section", "unit": "m"},
        "facility": FILE_COLUMNS["facility"],
        "name": {"description": "Name"},
        "extra": {"description": "Not in the files"},
    }


def test_columns_without_parquet(tmp_path):
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("Voirie")
    ds = cat.create_dataset("Voirie", "sources", "roads")
    (ds.path / "2026").mkdir()
    (ds.path / "2026" / "roads.csv").write_text("a\n1\n", encoding="utf-8")
    write_meta(ds, "columns:\n  a: {description: A}\n")
    assert ds.columns() == {"a": {"description": "A"}}
    with pytest.raises(ValueError, match="no Parquet"):
        ds.columns_template()
    readme = ds.readme()
    assert "| Name | Description | Unit |" in readme
    assert "| `a` | A |  |" in readme


def test_invalid_metadata_raises(catalog):
    ds = roads(catalog)
    write_meta(ds, "columns:\n  length: {unit: m}\n")
    with pytest.raises(MetadataError):
        ds.columns()


def test_columns_template(catalog):
    ds = roads(catalog)
    text = ds.columns_template()
    assert text.splitlines()[:3] == [
        "columns:",
        "  length:  # double",
        "    description: Length from the file",
    ]
    assert "  name:  # string" in text
    data = yaml.safe_load(text)
    assert data["columns"]["facility"] == FILE_COLUMNS["facility"]
    assert data["columns"]["name"] == {"description": ""}
    # refused until the empty descriptions are filled in
    assert validate_metadata({**yaml.safe_load(META), **data}) == [
        "column 'name': 'description' must be a non-empty text"
    ]


def test_check_clean_when_undocumented(tmp_path):
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("Voirie")
    ds = cat.create_dataset("Voirie", "data", "roads")
    write(ds.path / "roads.parquet")
    write_meta(ds)
    assert issues(cat) == []


def test_check_partly_documented(catalog):
    assert issues(catalog) == [
        ("Voirie/Data/roads", "Columns without documentation: name.")
    ]
    write_meta(roads(catalog), "columns:\n  name: {description: Name}\n")
    assert issues(catalog) == []


def test_check_documented_column_absent(catalog):
    write_meta(
        roads(catalog),
        "columns:\n  name: {description: Name}\n  extra: {description: X}\n",
    )
    assert issues(catalog) == [
        (
            "Voirie/Data/roads/metadata.yaml",
            "Documented column 'extra' is not in the files.",
        )
    ]


def test_check_invalid_columns_is_a_metadata_issue(catalog):
    write_meta(roads(catalog), "columns:\n  name: {unit: m}\n")
    problems = [i for i in catalog.check() if i.rule == "metadata"]
    assert [i.message for i in problems] == [
        "Column 'name': 'description' must be a non-empty text."
    ]


def test_collection_descriptions(catalog):
    collection = roads(catalog).collection()
    assert collection["table:columns"] == [
        {"name": "length", "type": "double", "description": "Length from the file"},
        {
            "name": "facility",
            "type": "string",
            "description": "Type of cycling facility",
        },
        {"name": "name", "type": "string"},
    ]


def test_readme(catalog):
    write_meta(roads(catalog), "columns:\n  name: {description: 'Name | label'}\n")
    readme = roads(catalog).readme()
    assert "| Name | Type | Description | Unit | Source |" in readme
    assert "| `length` | `double` | Length from the file | km |  |" in readme
    assert (
        "| `facility` | `string` | Type of cycling facility |  | `FACILITY` |" in readme
    )
    assert "| `name` | `string` | Name \\| label |  |  |" in readme
    assert "## Values\n\n`facility`:\n\n- `P`: Path\n- `L`: Lane\n" in readme


def test_readme_undocumented_unchanged(tmp_path):
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("Voirie")
    ds = cat.create_dataset("Voirie", "data", "roads")
    write(ds.path / "roads.parquet")
    write_meta(ds)
    readme = ds.readme()
    assert "| Name | Type |\n|---|---|\n| `length` | `double` |" in readme
    assert "## Values" not in readme
