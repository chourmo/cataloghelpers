import json

import provenancehelpers as ph
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cataloghelpers import Catalog
from cataloghelpers.stac import PROCESSING_EXTENSION, lineage


def write(path, provenance=None, metadata=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.table({"id": [1, 2]})
    if metadata:
        table = table.replace_schema_metadata(metadata)
    if provenance is not None:
        table = ph.attach(table, provenance)
    pq.write_table(table, path)
    return path


def block(created, edition="2026-03-15", dataset="BDTOPO/Sources/bdtopo"):
    prov = ph.make_provenance(
        "cataloghelpers",
        format_version="1.0",
        software=["pyarrow"],
        sources=[ph.source("/home/me/BDT.gpkg", edition=edition, dataset=dataset)],
        parameters={"rural": False},
        created=created,
    )
    return ph.add_step(prov, "filter", {"length": 20})


@pytest.fixture
def catalog(tmp_path):
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("BDTOPO")
    cat.create_dataset("BDTOPO", "sources", "bdtopo").write_metadata_template()
    cat.create_theme("Voirie")
    ds = cat.create_dataset("Voirie", "data", "network")
    ds.write_metadata_template()
    write(
        ds.partition_path(year=2025) / "a.parquet", block("2025-06-01T10:00:00+00:00")
    )
    write(
        ds.partition_path(year=2026) / "a.parquet", block("2026-06-01T10:00:00+02:00")
    )
    return cat


def test_dataset_provenance(catalog):
    prov = catalog.dataset("Voirie", "data", "network").provenance()
    assert prov["created"] == "2026-06-01T10:00:00+02:00"  # the most recent
    assert prov["producer"]["name"] == "cataloghelpers"


def test_dataset_without_provenance(catalog):
    ds = catalog.create_dataset("Voirie", "data", "plain")
    write(ds.path / "a.parquet")
    assert ds.provenance() is None


def test_old_block_is_ignored(catalog):
    ds = catalog.create_dataset("Voirie", "data", "old")
    attrs = {"provenance": {"format": "0.4", "source": {"fichier": "BDT.gpkg"}}}
    write(ds.path / "a.parquet", metadata={b"PANDAS_ATTRS": json.dumps(attrs)})
    assert ds.provenance() is None


def test_collection_processing(catalog):
    c = catalog.dataset("Voirie", "data", "network").collection()
    assert PROCESSING_EXTENSION in c["stac_extensions"]
    processor = c["providers"][-1]
    assert processor["name"] == "cataloghelpers"
    assert processor["roles"] == ["processor"]
    assert processor["processing:datetime"] == "2026-06-01T08:00:00Z"
    assert set(processor["processing:software"]) == {"cataloghelpers", "pyarrow"}
    assert "steps: filter" in processor["processing:lineage"]
    assert "sources: BDT.gpkg (2026-03-15)" in processor["processing:lineage"]
    asset = c["assets"]["year=2025/a.parquet"]
    assert asset["processing:datetime"] == "2025-06-01T10:00:00Z"


def test_collection_derived_from_sources(catalog):
    c = catalog.dataset("Voirie", "data", "network").collection()
    derived = [link["href"] for link in c["links"] if link["rel"] == "derived_from"]
    assert derived == ["../../../BDTOPO/Sources/bdtopo/collection.json"]


def test_collection_derived_from_not_repeated(catalog):
    ds = catalog.dataset("Voirie", "data", "network")
    text = ds.metadata_path.read_text().replace(
        "# derived_from:             # datasets this one is made from: "
        "theme/category/dataset\n#   - Theme/Sources/dataset",
        "derived_from:\n  - BDTOPO/Sources/bdtopo",
    )
    ds.metadata_path.write_text(text)
    assert ds.metadata()["derived_from"] == ["BDTOPO/Sources/bdtopo"]
    derived = [
        link for link in ds.collection()["links"] if link["rel"] == "derived_from"
    ]
    assert len(derived) == 1


def test_collection_without_provenance(catalog):
    ds = catalog.create_dataset("Voirie", "data", "plain")
    write(ds.path / "a.parquet")
    ds.write_metadata_template()
    c = ds.collection()
    assert PROCESSING_EXTENSION not in c["stac_extensions"]
    assert all(p.get("roles") != ["processor"] for p in c.get("providers", []))


def test_template_providers_not_changed(catalog):
    ds = catalog.dataset("Voirie", "data", "network")
    ds.collection()
    assert len(ds.metadata()["providers"]) == 1


def test_lineage_minimal():
    prov = ph.make_provenance("cataloghelpers", created="2026-01-01T00:00:00Z")
    assert lineage(prov).startswith("cataloghelpers")


def test_readme_provenance(catalog):
    text = catalog.dataset("Voirie", "data", "network").readme()
    assert "| Produced by | cataloghelpers " in text
    assert "(format 1.0), 2026-06-01 |" in text
    assert "| Source file | `BDT.gpkg` (2026-03-15) |" in text
    assert "| Steps | filter |" in text


def test_check_provenance(catalog):
    ds = catalog.dataset("Voirie", "data", "network")
    attrs = {"provenance": {"format": "0.4"}}
    write(
        ds.partition_path(year=2027) / "a.parquet",
        metadata={b"PANDAS_ATTRS": json.dumps(attrs)},
    )
    found = [(i.path, i.rule) for i in catalog.check() if i.rule == "provenance"]
    assert found == [("Voirie/Data/network/year=2027/a.parquet", "provenance")]
    message = next(i.message for i in catalog.check() if i.rule == "provenance")
    assert "older format" in message


def test_write_stac_with_provenance(catalog):
    pystac = pytest.importorskip("pystac")
    catalog.write_stac()
    root = pystac.Catalog.from_file(str(catalog.path / "catalog.json"))
    network = next(c for c in root.get_all_collections() if c.id == "data-network")
    assert network.providers[-1].roles == ["processor"]
