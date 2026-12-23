import json
import os

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cataloghelpers import Catalog, SchemaChangeError
from cataloghelpers.manifest import manifest_files, sha256


def write(path, columns=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table(columns or {"id": [1, 2]}), path)
    return path


@pytest.fixture
def catalog(tmp_path):
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("Voirie")
    ds = cat.create_dataset("Voirie", "data", "network")
    write(ds.partition_path(year=2025) / "a.parquet")
    write(ds.partition_path(year=2026) / "a.parquet")
    src = cat.create_dataset("Voirie", "sources", "bdtopo")
    (src.new_edition("2026-03") / "roads.gpkg").write_text("gpkg")
    return cat


@pytest.fixture
def network(catalog):
    return catalog.dataset("Voirie", "data", "network")


def test_no_snapshot(network):
    assert network.snapshots() == []
    assert network.latest_snapshot() is None
    changes = network.changes()
    assert changes["added"] == ["year=2025/a.parquet", "year=2026/a.parquet"]
    assert changes["schema"]["added"] == ["id"]


def test_write_snapshot(network):
    snap = network.write_snapshot(tags=["edition-2026"])
    assert snap.number == 1
    assert snap.tags == ["edition-2026"]
    assert snap.schema == [["id", "int64"]]
    assert snap.schema_version == 1
    assert snap.rows == 4
    assert snap.size > 0
    first = snap.files[0]
    assert first["path"] == "year=2025/a.parquet"
    assert first["partition"] == {"year": "2025"}
    assert first["rows"] == 2
    assert "sha256" not in first
    assert snap.path.parent.name == "_manifest"
    assert snap.data["parent"] is None


def test_snapshot_files_are_ignored(network):
    network.write_snapshot()
    assert all("_manifest" not in str(f) for f in network.files())
    assert network.changes() == {
        "added": [],
        "removed": [],
        "modified": [],
        "schema": {"added": [], "removed": [], "changed": []},
    }


def test_snapshot_excludes_catalog_files(network):
    network.write_metadata_template()
    snap = network.write_snapshot()
    assert [f["path"] for f in snap.files] == [
        "year=2025/a.parquet",
        "year=2026/a.parquet",
    ]


def test_snapshot_editions_and_checksum(catalog):
    ds = catalog.dataset("Voirie", "sources", "bdtopo")
    snap = ds.write_snapshot(checksum=True)
    entry = snap.files[0]
    assert entry["edition"] == "2026-03"
    assert entry["sha256"] == sha256(ds.path / "2026-03" / "roads.gpkg")
    assert snap.schema is None and snap.schema_version is None
    assert snap.rows is None


def test_snapshots_are_appended(network):
    first = network.write_snapshot(tags=["edition-2025"])
    write(network.partition_path(year=2027) / "a.parquet")
    second = network.write_snapshot()
    assert [s.number for s in network.snapshots()] == [1, 2]
    assert second.data["parent"] == first.path.name
    assert (
        first.path.read_text()
        == json.dumps(first.data, ensure_ascii=False, indent=2) + "\n"
    )
    assert network.latest_snapshot() == second
    assert network.latest_snapshot("latest") == second
    assert network.latest_snapshot("edition-2025") == first
    assert network.latest_snapshot("missing") is None


def test_changes(network):
    network.write_snapshot()
    write(network.partition_path(year=2027) / "a.parquet")
    (network.path / "year=2025" / "a.parquet").unlink()
    path = network.path / "year=2026" / "a.parquet"
    write(path, {"id": [1, 2, 3]})
    os.utime(path, (1, 1))
    changes = network.changes()
    assert changes["added"] == ["year=2027/a.parquet"]
    assert changes["removed"] == ["year=2025/a.parquet"]
    assert changes["modified"] == ["year=2026/a.parquet"]


def test_schema_added_column(network):
    network.write_snapshot()
    for f in network.files():
        write(f, {"id": [1], "name": ["a"]})
    snap = network.write_snapshot()
    assert snap.schema_version == 2
    assert snap.data["schema_changes"]["added"] == ["name"]


def test_schema_unchanged_keeps_version(network):
    network.write_snapshot()
    assert network.write_snapshot().schema_version == 1


def test_schema_change_refused(network):
    network.write_snapshot()
    for f in network.files():
        write(f, {"id": ["a"]})
    with pytest.raises(SchemaChangeError, match="changed: id") as e:
        network.write_snapshot()
    assert e.value.changes["changed"] == ["id (int64 → string)"]
    assert len(network.snapshots()) == 1
    snap = network.write_snapshot(allow_schema_change=True)
    assert snap.schema_version == 2


def test_schema_removed_column_refused(network):
    for f in network.files():
        write(f, {"id": [1], "name": ["a"]})
    network.write_snapshot()
    for f in network.files():
        write(f, {"id": [1]})
    with pytest.raises(SchemaChangeError, match="removed: name"):
        network.write_snapshot()


@pytest.mark.parametrize("tag", ["latest", "with space", "", "-x"])
def test_invalid_tags(network, tag):
    with pytest.raises(ValueError):
        network.write_snapshot(tags=[tag])


def test_single_file_snapshot(catalog):
    write(catalog.path / "Voirie" / "Data" / "loose.parquet")
    loose = catalog.dataset("Voirie", "data", "loose.parquet")
    assert loose.snapshots() == []
    with pytest.raises(ValueError, match="single file"):
        loose.write_snapshot()


def test_inventory_snapshot(catalog, network):
    network.write_snapshot()
    network.write_snapshot()
    rows = {r["dataset"]: r for r in catalog.inventory()}
    assert rows["network"]["snapshot"] == 2
    assert rows["bdtopo"]["snapshot"] is None


def test_readme_and_stac_snapshot(network):
    network.write_metadata_template()
    network.write_snapshot(tags=["edition-2026"])
    assert "| Snapshot | 1, " in network.readme()
    assert "(edition-2026) |" in network.readme()
    c = network.collection()
    assert c["cataloghelpers:snapshot"] == 1
    assert c["cataloghelpers:schema_version"] == 1


# --- check ----------------------------------------------------------------


def rules(catalog):
    return [
        (i.path, i.rule)
        for i in catalog.check()
        if i.rule in ("manifest", "schema-change")
    ]


def test_check_snapshots_clean(catalog, network):
    network.write_snapshot()
    assert rules(catalog) == []


def test_check_schema_change(catalog, network):
    network.write_snapshot()
    for f in network.files():
        write(f, {"id": ["a"]})
    assert rules(catalog) == [("Voirie/Data/network", "schema-change")]


def test_check_invalid_and_duplicate_manifests(catalog, network):
    first = network.write_snapshot()
    twin = first.path.with_name("000001-ffffffff.json")
    twin.write_text(first.path.read_text())
    bad = first.path.with_name("000002-00000000.json")
    bad.write_text("{")
    found = rules(catalog)
    assert ("Voirie/Data/network/_manifest/000002-00000000.json", "manifest") in found
    assert sum(1 for path, _ in found if path.endswith(".json")) == 3
    with pytest.raises(ValueError, match="Invalid manifest"):
        network.snapshots()


def test_manifest_files_ignore_other_names(network):
    network.write_snapshot()
    (network.path / "_manifest" / "notes.txt").write_text("x")
    assert len(manifest_files(network.path)) == 1
