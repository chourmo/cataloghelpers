import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from cataloghelpers import Catalog
from cataloghelpers.metadata import (
    TEMPLATE,
    MetadataError,
    to_datetime,
    validate_metadata,
)
from cataloghelpers.readme import GENERATED_MARK
from cataloghelpers.stac import to_wgs84

META = """\
metadata_version: 1
title: BD TOPO D013
description: >
  Base topographique, département 13.
license: etalab-2.0
providers:
  - name: IGN
    roles: [producer, licensor]
    url: https://www.ign.fr
via: https://geoservices.ign.fr/bdtopo
keywords: [voirie]
documentation:
  - DC BDTOPO.pdf
notes: Mise à jour trimestrielle.
"""


def geoparquet(path, bbox, crs="absent", rows=3):
    """A Parquet file with GeoParquet metadata (no geometry is read)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    column = {"encoding": "WKB", "geometry_types": [], "bbox": bbox}
    if crs != "absent":
        column["crs"] = crs
    geo = {
        "version": "1.1.0",
        "primary_column": "geometry",
        "columns": {"geometry": column},
    }
    table = pa.table({"id": list(range(rows)), "geometry": [b"\x00"] * rows})
    table = table.replace_schema_metadata({"geo": json.dumps(geo)})
    pq.write_table(table, path)
    return path


@pytest.fixture
def catalog(tmp_path):
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("BDTOPO")
    bdtopo = cat.create_dataset("BDTOPO", "sources", "bdtopo_d013")
    for edition in ["2025-03-15", "2026-03-15"]:
        (bdtopo.new_edition(edition) / "roads.gpkg").write_text(edition)
    (bdtopo.path / "metadata.yaml").write_text(META, encoding="utf-8")
    (bdtopo.path / "DC BDTOPO.pdf").write_text("pdf")

    cat.create_theme("Voirie")
    network = cat.create_dataset("Voirie", "data", "network")
    geoparquet(
        network.partition_path(year=2025) / "data-0.parquet", [4.0, 43.0, 5.0, 44.0]
    )
    geoparquet(
        network.partition_path(year=2026) / "data-0.parquet", [5.0, 43.5, 5.5, 44.5]
    )
    network.metadata_path.write_text(
        "metadata_version: 1\ntitle: Réseau\ndescription: Réseau routier.\n"
        "license: ODbL-1.0\nderived_from: [BDTOPO/Sources/bdtopo_d013]\n",
        encoding="utf-8",
    )
    return cat


# --- metadata.yaml --------------------------------------------------------


def test_metadata(catalog):
    meta = catalog.dataset("BDTOPO", "sources", "bdtopo_d013").metadata()
    assert meta["title"] == "BD TOPO D013"
    assert meta["providers"][0]["roles"] == ["producer", "licensor"]


def test_metadata_none(catalog):
    assert catalog.create_dataset("Voirie", "data", "empty").metadata() is None
    (catalog.path / "Voirie" / "Data" / "loose.parquet").write_text("x")
    loose = catalog.dataset("Voirie", "data", "loose.parquet")
    assert loose.metadata_path is None
    assert loose.metadata() is None


def test_template_is_valid(catalog):
    ds = catalog.create_dataset("Voirie", "data", "new")
    path = ds.write_metadata_template()
    assert path.read_text(encoding="utf-8") == TEMPLATE
    assert validate_metadata(yaml.safe_load(TEMPLATE)) == []
    with pytest.raises(FileExistsError):
        ds.write_metadata_template()
    ds.write_metadata_template(overwrite=True)


def test_template_single_file(catalog):
    (catalog.path / "Voirie" / "Data" / "loose.parquet").write_text("x")
    with pytest.raises(ValueError, match="single file"):
        catalog.dataset("Voirie", "data", "loose.parquet").write_metadata_template()


def test_invalid_metadata(catalog):
    ds = catalog.create_dataset("Voirie", "data", "bad")
    ds.metadata_path.write_text("title: x\nother: 1\n")
    with pytest.raises(MetadataError) as e:
        ds.metadata()
    assert "'license' is required" in e.value.problems
    assert "unknown keys: other" in e.value.problems


def test_not_yaml(catalog):
    ds = catalog.create_dataset("Voirie", "data", "bad")
    ds.metadata_path.write_text("title: [x\n")
    with pytest.raises(MetadataError, match="not valid YAML"):
        ds.metadata()
    ds.metadata_path.write_text("- a list\n")
    with pytest.raises(MetadataError, match="mapping"):
        ds.metadata()


VALID = {
    "metadata_version": 1,
    "title": "t",
    "description": "d",
    "license": "other",
}


@pytest.mark.parametrize(
    "extra, message",
    [
        ({"metadata_version": 2}, "'metadata_version' must be 1"),
        ({"title": " "}, "'title' must be a non-empty text"),
        ({"providers": [{"roles": ["producer"]}]}, "provider 1 must have a 'name'"),
        ({"providers": [{"name": "x", "roles": ["owner"]}]}, "roles must be among"),
        ({"providers": [{"name": "x", "email": "a"}]}, "unknown keys email"),
        ({"providers": "IGN"}, "'providers' must be a list"),
        ({"via": "www.ign.fr"}, "'via' must be an http(s) URL"),
        ({"keywords": "roads"}, "'keywords' must be a list of texts"),
        ({"documentation": ["../x.pdf"]}, "must be inside the dataset"),
        ({"derived_from": ["BDTOPO/bdtopo"]}, "must be theme/category/dataset"),
        ({"derived_from": ["BDTOPO/Raw/bdtopo"]}, "is not Sources or Data"),
        ({"temporal": ["2026-01-01"]}, "'temporal' must be [start, end]"),
        ({"temporal": [None, None]}, "'temporal' must be [start, end]"),
        ({"temporal": ["2026-02-01", "2026-01-01"]}, "the start is after the end"),
        ({"download": []}, "'download' must be a mapping"),
    ],
)
def test_validate_metadata(extra, message):
    problems = validate_metadata(VALID | extra)
    assert any(message in p for p in problems), problems


def test_validate_metadata_temporal_dates():
    # YAML reads unquoted dates as datetime.date
    data = yaml.safe_load("temporal: [2026-03-15, null]")
    assert validate_metadata(VALID | data) == []


@pytest.mark.parametrize(
    "value, expected",
    [
        ("2026-03-15", "2026-03-15T00:00:00Z"),
        ("2026-03-15T10:30:00+02:00", "2026-03-15T08:30:00Z"),
        (None, None),
    ],
)
def test_to_datetime(value, expected):
    assert to_datetime(value) == expected


# --- check ----------------------------------------------------------------


def test_check_metadata(catalog):
    assert [i for i in catalog.check() if i.rule.startswith("metadata")] == []
    ds = catalog.dataset("Voirie", "data", "network")
    ds.metadata_path.write_text(
        "metadata_version: 1\ntitle: R\ndescription: R\nlicense: other\n"
        "derived_from: [BDTOPO/Sources/missing]\ndocumentation: [doc.pdf]\n"
    )
    catalog.create_dataset("Voirie", "data", "other")
    found = [
        (i.path, i.rule, i.message) for i in catalog.check() if "metadata" in i.rule
    ]
    assert found == [
        (
            "Voirie/Data/network/metadata.yaml",
            "metadata",
            "Documentation 'doc.pdf' does not exist.",
        ),
        (
            "Voirie/Data/network/metadata.yaml",
            "metadata",
            "Dataset 'BDTOPO/Sources/missing' of derived_from does not exist.",
        ),
        ("Voirie/Data/other", "metadata-missing", "Add a metadata.yaml."),
    ]


def test_check_invalid_metadata(catalog):
    ds = catalog.dataset("Voirie", "data", "network")
    ds.metadata_path.write_text("title: [x\n")
    rules = [i.rule for i in catalog.check() if i.path.endswith("metadata.yaml")]
    assert rules == ["metadata"]


# --- STAC -----------------------------------------------------------------


def test_collection(catalog):
    c = catalog.dataset("BDTOPO", "sources", "bdtopo_d013").collection()
    assert c["type"] == "Collection"
    assert c["id"] == "sources-bdtopo_d013"
    assert c["license"] == "etalab-2.0"
    assert c["description"] == "Base topographique, département 13."
    assert c["extent"]["temporal"]["interval"] == [
        ["2025-03-15T00:00:00Z", "2026-03-15T00:00:00Z"]
    ]
    assert c["extent"]["spatial"]["bbox"] == [[-180.0, -90.0, 180.0, 90.0]]
    assert c["cataloghelpers:editions"] == ["2025-03-15", "2026-03-15"]
    assert {link["rel"] for link in c["links"]} == {"root", "parent", "via"}
    assets = c["assets"]
    assert assets["DC BDTOPO.pdf"]["href"] == "./DC BDTOPO.pdf"
    assert assets["DC BDTOPO.pdf"]["roles"] == ["metadata"]
    assert assets["metadata.yaml"]["roles"] == ["metadata"]
    assert assets["2026-03-15/roads.gpkg"]["roles"] == ["data"]
    assert assets["2026-03-15/roads.gpkg"]["file:size"] == len("2026-03-15")


def test_collection_parquet(catalog):
    c = catalog.dataset("Voirie", "data", "network").collection()
    assert c["extent"]["spatial"]["bbox"] == [[4.0, 43.0, 5.5, 44.5]]
    assert c["extent"]["temporal"]["interval"] == [[None, None]]
    assert c["table:columns"] == [
        {"name": "id", "type": "int64"},
        {"name": "geometry", "type": "binary"},
    ]
    assert c["table:row_count"] == 6
    assert c["cataloghelpers:partition_keys"] == ["year"]
    assert c["cataloghelpers:partitions"] == 2
    derived = [link for link in c["links"] if link["rel"] == "derived_from"]
    assert derived[0]["href"] == "../../../BDTOPO/Sources/bdtopo_d013/collection.json"
    assert c["assets"]["year=2025/data-0.parquet"]["table:row_count"] == 3


def test_collection_without_metadata(catalog):
    with pytest.raises(FileNotFoundError):
        catalog.create_dataset("Voirie", "data", "empty").collection()


def test_collection_many_files(catalog, monkeypatch):
    monkeypatch.setattr("cataloghelpers.stac.MAX_ASSETS", 1)
    c = catalog.dataset("Voirie", "data", "network").collection()
    assert "assets" not in c
    # data files only: not metadata.yaml
    assert c["cataloghelpers:files"] == 2
    assert c["cataloghelpers:size"] > 0


def test_files_count_excludes_catalog_files(catalog):
    ds = catalog.dataset("BDTOPO", "sources", "bdtopo_d013")
    ds.write_readme()
    c = ds.collection()
    # two editions; not the documentation, metadata.yaml or README.md
    assert c["cataloghelpers:files"] == 2
    assert "| Files | 2, 20 B |" in ds.readme()


def test_check_geoparquet(catalog):
    ds = catalog.dataset("Voirie", "data", "network")
    path = ds.partition_path(year=2027) / "data-0.parquet"
    pq.write_table(pa.table({"id": [1], "geometry": [b"\x00"]}), path)
    found = [(i.path, i.rule) for i in catalog.check() if i.rule == "geoparquet"]
    assert found == [("Voirie/Data/network/year=2027/data-0.parquet", "geoparquet")]


def test_to_wgs84_projected():
    pyproj = pytest.importorskip("pyproj")
    crs = pyproj.CRS.from_epsg(2154).to_json_dict()
    bbox = to_wgs84([892000.0, 6247000.0, 895000.0, 6250000.0], crs)
    assert 5.3 < bbox[0] < bbox[2] < 5.5
    assert 43.2 < bbox[1] < bbox[3] < 43.4


def test_to_wgs84_unknown_crs():
    assert to_wgs84([0, 0, 1, 1], None) is None
    assert to_wgs84([0, 0, 1, 1], "OGC:CRS84") == [0.0, 0.0, 1.0, 1.0]


def test_write_stac(catalog):
    pystac = pytest.importorskip("pystac")
    written = catalog.write_stac(description="Test catalog.")
    names = sorted(p.relative_to(catalog.path).as_posix() for p in written)
    assert names == [
        "BDTOPO/Sources/bdtopo_d013/collection.json",
        "BDTOPO/catalog.json",
        "Voirie/Data/network/collection.json",
        "Voirie/catalog.json",
        "catalog.json",
    ]
    root = pystac.Catalog.from_file(str(catalog.path / "catalog.json"))
    collections = sorted(c.id for c in root.get_all_collections())
    assert collections == ["data-network", "sources-bdtopo_d013"]
    network = next(c for c in root.get_all_collections() if c.id == "data-network")
    assert network.extent.spatial.bboxes == [[4.0, 43.0, 5.5, 44.5]]
    assert root.description == "Test catalog."


def test_write_stac_spaces_and_accents(catalog):
    pystac = pytest.importorskip("pystac")
    catalog.create_theme("Ville quart heure")
    ds = catalog.create_dataset("Ville quart heure", "data", "accès")
    geoparquet(ds.path / "data-0.parquet", [5.0, 43.0, 5.1, 43.1])
    ds.write_metadata_template()
    catalog.write_stac()
    root = pystac.Catalog.from_file(str(catalog.path / "catalog.json"))
    assert "data-accès" in {c.id for c in root.get_all_collections()}


# --- README ---------------------------------------------------------------


def test_readme(catalog):
    ds = catalog.dataset("Voirie", "data", "network")
    text = ds.readme()
    assert text.startswith(GENERATED_MARK)
    assert "# Réseau" in text
    assert "| Derived from | `BDTOPO/Sources/bdtopo_d013` |" in text
    assert "| Partitions | 2 (year) |" in text
    assert "| `geometry` | `binary` |" in text
    assert "| Rows | 6 |" in text


def test_readme_sources(catalog):
    text = catalog.dataset("BDTOPO", "sources", "bdtopo_d013").readme()
    assert "| Provider | [IGN](https://www.ign.fr) (producer, licensor) |" in text
    assert "| Editions | 2025-03-15, 2026-03-15 |" in text
    assert "| Period | 2025-03-15 – 2026-03-15 |" in text
    assert "- [DC BDTOPO.pdf](./DC%20BDTOPO.pdf)" in text
    assert "## Notes" in text


def test_write_readmes(catalog):
    paths = catalog.write_readmes()
    assert len(paths) == 2
    assert all(p.read_text(encoding="utf-8").startswith(GENERATED_MARK) for p in paths)
    catalog.write_readmes()  # generated READMEs are replaced
    c = catalog.dataset("Voirie", "data", "network").collection()
    assert any(link["rel"] == "describedby" for link in c["links"])


def test_write_readme_keeps_handwritten(catalog):
    ds = catalog.dataset("Voirie", "data", "network")
    (ds.path / "README.md").write_text("# Mine\n")
    with pytest.raises(FileExistsError, match="not generated"):
        ds.write_readme()
    assert (ds.path / "README.md").read_text() == "# Mine\n"
