import unicodedata

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cataloghelpers import (
    RULES,
    Catalog,
    Category,
    Dataset,
    NotFoundError,
    is_edition_name,
)


def write_parquet(path, columns=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = columns or {"id": [1, 2]}
    pq.write_table(pa.table(columns), path)
    return path


@pytest.fixture
def catalog(tmp_path):
    """Sources with editions, a partitioned Data dataset, a loose file."""
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("roads")
    sources = cat.path / "roads" / "Sources"
    for edition in ["2025-03", "2026-03"]:
        (sources / "bdtopo" / edition).mkdir(parents=True)
        (sources / "bdtopo" / edition / "roads.gpkg").write_text(edition)
    (sources / "bdtopo" / "_manifest").mkdir()
    (sources / "bdtopo" / "_manifest" / "v1.json").write_text("{}")
    (sources / "loose.csv").write_text("a")
    data = cat.path / "roads" / "Data" / "network"
    for year, week in [(2025, 52), (2026, 1), (2026, 2)]:
        write_parquet(data / f"year={year}" / f"week={week}" / "data-0.parquet")
    return cat


# --- editions -----------------------------------------------------------


@pytest.mark.parametrize("name", ["2026", "2026-09", "2026-03-15"])
def test_edition_names(name):
    assert is_edition_name(name)


@pytest.mark.parametrize("name", ["26", "2026-13", "2026-9", "PACA 2024", "2026_09"])
def test_bad_edition_names(name):
    assert not is_edition_name(name)


def test_editions_and_latest_edition(catalog):
    ds = catalog.dataset("roads", "sources", "bdtopo")
    assert ds.editions() == ["2025-03", "2026-03"]
    assert ds.latest_edition() == "2026-03"
    assert ds.edition_path() == ds.path / "2026-03"
    assert ds.edition_path("2025-03") == ds.path / "2025-03"


def test_edition_path_missing(catalog):
    ds = catalog.dataset("roads", "sources", "bdtopo")
    with pytest.raises(NotFoundError):
        ds.edition_path("2024")


def test_latest_edition_without_edition(catalog):
    ds = catalog.dataset("roads", "data", "network")
    assert ds.editions() == []
    with pytest.raises(LookupError):
        ds.latest_edition()


def test_new_edition(catalog):
    ds = catalog.dataset("roads", "sources", "bdtopo")
    path = ds.new_edition("2026-09")
    assert path.is_dir()
    assert ds.latest_edition() == "2026-09"
    with pytest.raises(FileExistsError):
        ds.new_edition("2026-09")
    with pytest.raises(ValueError, match="ISO"):
        ds.new_edition("septembre")


def test_edition_files(catalog):
    ds = catalog.dataset("roads", "sources", "bdtopo")
    assert [p.read_text() for p in ds.files(edition="2025-03")] == ["2025-03"]
    # the _manifest folder is ignored
    assert len(ds.files()) == 2


# --- partitions ---------------------------------------------------------


def test_partitions(catalog):
    ds = catalog.dataset("roads", "data", "network")
    assert ds.partition_keys() == ["year", "week"]
    assert ds.partitions() == [
        {"year": "2025", "week": "52"},
        {"year": "2026", "week": "1"},
        {"year": "2026", "week": "2"},
    ]


def test_files_filtered_by_partition(catalog):
    ds = catalog.dataset("roads", "data", "network")
    assert len(ds.files("*.parquet")) == 3
    files = ds.files(where={"year": 2026})
    assert [f.parent.name for f in files] == ["week=1", "week=2"]
    assert len(ds.files(where={"year": 2026, "week": "2"})) == 1
    assert ds.files(where={"year": 2024}) == []
    with pytest.raises(ValueError, match="Unknown"):
        ds.files(where={"month": 1})


def test_partition_path(catalog):
    ds = catalog.dataset("roads", "data", "network")
    path = ds.partition_path(year=2026, week=3)
    assert path == ds.path / "year=2026" / "week=3"
    assert path.is_dir()


@pytest.mark.parametrize(
    "values",
    [{}, {"week": 3, "year": 2026}, {"year": 2026}, {"year": "a/b", "week": 1}],
)
def test_partition_path_invalid(catalog, values):
    ds = catalog.dataset("roads", "data", "network")
    with pytest.raises(ValueError):
        ds.partition_path(**values)


def test_partition_path_new_dataset(catalog):
    ds = catalog.create_dataset("roads", "data", "stops")
    assert ds.partition_path(year=2026).name == "year=2026"


# --- datasets of a catalog ----------------------------------------------


def test_datasets(catalog):
    sources = catalog.datasets("roads", "sources")
    assert [d.name for d in sources] == ["bdtopo", "loose.csv"]
    assert [d.is_file for d in sources] == [False, True]
    assert all(d.category is Category.SOURCES for d in sources)
    assert [d.name for d in catalog.datasets("roads", "data")] == ["network"]


def test_datasets_missing_category(catalog):
    (catalog.path / "bare").mkdir()
    assert catalog.datasets("bare", "data") == []


def test_dataset_lookup_case_and_normalization(catalog):
    nfd = unicodedata.normalize("NFD", "Réseau")
    (catalog.path / "roads" / "Data" / nfd).mkdir()
    ds = catalog.dataset("ROADS", "data", "réseau")
    assert ds.path.name == nfd
    assert ds.name == unicodedata.normalize("NFC", "Réseau")
    assert ds.theme == "roads"


def test_dataset_missing(catalog):
    with pytest.raises(NotFoundError, match="does not exist"):
        catalog.dataset("roads", "sources", "missing")


@pytest.mark.parametrize("name", ["_manifest", "", "../roads"])
def test_dataset_invalid_name(catalog, name):
    with pytest.raises(ValueError, match="Invalid"):
        catalog.dataset("roads", "sources", name)


def test_create_dataset(catalog):
    (catalog.path / "bare").mkdir()
    ds = catalog.create_dataset("bare", "data", "Bâti")
    assert ds.path == catalog.path / "bare" / "Data" / "Bâti"
    assert catalog.create_dataset("bare", "data", "BÂTI") == ds


@pytest.mark.parametrize("name", ["", "_x", ".x", "a/b"])
def test_create_dataset_invalid_name(catalog, name):
    with pytest.raises(ValueError, match="Invalid"):
        catalog.create_dataset("roads", "data", name)


def test_create_dataset_over_a_file(catalog):
    with pytest.raises(ValueError, match="is a file"):
        catalog.create_dataset("roads", "sources", "loose.csv")


def test_create_dataset_requires_theme(catalog):
    with pytest.raises(NotFoundError, match="does not exist"):
        catalog.create_dataset("missing", "data", "x")


def test_single_file_dataset(catalog):
    ds = catalog.dataset("roads", "sources", "LOOSE.csv")
    assert ds.is_file
    assert ds.files() == [ds.path]
    assert ds.files("*.parquet") == []
    assert ds.editions() == []
    assert ds.partitions() == []
    with pytest.raises(ValueError):
        ds.new_edition("2026")
    with pytest.raises(ValueError):
        ds.partition_path(year=2026)


def test_dataset_repr(catalog):
    ds = catalog.dataset("roads", "data", "network")
    assert repr(ds) == "Dataset(theme='roads', category='Data', name='network')"
    assert isinstance(ds, Dataset)


# --- inventory ----------------------------------------------------------


def test_inventory(catalog):
    rows = {(r["dataset"], r["edition"]): r for r in catalog.inventory()}
    assert set(rows) == {
        ("bdtopo", "2025-03"),
        ("bdtopo", "2026-03"),
        ("loose.csv", None),
        ("network", None),
    }
    assert rows["bdtopo", "2026-03"]["kind"] == "editions"
    assert rows["bdtopo", "2026-03"]["files"] == 1
    assert rows["bdtopo", "2026-03"]["size"] == len("2026-03")
    assert rows["loose.csv", None]["kind"] == "file"
    network = rows["network", None]
    assert (network["kind"], network["partitions"], network["files"]) == (
        "partitioned",
        3,
        3,
    )
    assert network["modified"] is not None
    assert network["category"] == "Data"


def test_inventory_of_a_theme(catalog):
    catalog.create_theme("air")
    (catalog.path / "air" / "Data" / "x.parquet").write_text("x")
    assert {r["theme"] for r in catalog.inventory("air")} == {"air"}
    assert len(catalog.inventory()) == 5


def test_inventory_empty_folder(catalog):
    catalog.create_dataset("roads", "data", "empty")
    row = [r for r in catalog.inventory() if r["dataset"] == "empty"][0]
    assert (row["kind"], row["files"], row["size"], row["modified"]) == (
        "folder",
        0,
        0,
        None,
    )


# --- check --------------------------------------------------------------


def rules(issues):
    """The issues, without the missing metadata.yaml (see test_metadata.py)."""
    return sorted((i.path, i.rule) for i in issues if i.rule != "metadata-missing")


def test_check_clean_catalog(tmp_path):
    cat = Catalog(tmp_path, create=True)
    cat.create_theme("roads")
    ds = cat.create_dataset("roads", "sources", "bdtopo")
    (ds.new_edition("2026") / "roads.gpkg").write_text("x")
    data = cat.create_dataset("roads", "data", "network")
    write_parquet(data.partition_path(year=2026) / "data-0.parquet")
    write_parquet(data.partition_path(year=2025) / "data-0.parquet")
    (data.path / "README.md").write_text("x")
    ds.write_metadata_template()
    data.write_metadata_template()
    assert cat.check() == []


def test_check_loose_files(catalog):
    assert rules(catalog.check()) == [("roads/Sources/loose.csv", "loose-file")]


def test_check_rules(catalog):
    root = catalog.path / "roads"
    (root / "Data" / "résultats v7.parquet").write_text("x")
    (root / "Data" / "other").mkdir()
    (root / "Data" / "other" / "table.csv").write_text("x")
    (root / "Sources" / "PACA 2024").mkdir()
    (root / "Sources" / "PACA 2024" / "gtfs.zip").write_text("x")
    (root / "Sources" / "bdtopo" / "last").mkdir()
    (root / "Sources" / "bdtopo" / "last" / "fix.ipynb").write_text("x")
    (root / "Sources" / "~$notes.xlsx").write_text("x")
    catalog.create_dataset("roads", "data", "empty")
    issues = catalog.check()
    assert rules(issues) == [
        ("roads/Data/empty", "empty"),
        ("roads/Data/other/table.csv", "data-format"),
        ("roads/Data/résultats v7.parquet", "loose-file"),
        ("roads/Data/résultats v7.parquet", "name"),
        ("roads/Sources/PACA 2024", "name"),
        ("roads/Sources/bdtopo/last", "edition-name"),
        ("roads/Sources/bdtopo/last/fix.ipynb", "unwanted-file"),
        ("roads/Sources/loose.csv", "loose-file"),
        ("roads/Sources/~$notes.xlsx", "unwanted-file"),
    ]
    names = [i.message for i in issues if i.path.endswith("v7.parquet")]
    assert "File name contains a space and a version number." in names
    assert {i.rule for i in issues} <= set(RULES)


def test_check_partitions(catalog):
    data = catalog.path / "roads" / "Data" / "network"
    (data / "misc").mkdir()
    write_parquet(data / "misc" / "a.parquet")
    write_parquet(data / "week=3" / "a.parquet")
    write_parquet(data / "year=2026" / "beside.parquet")
    found = [(i.path, i.rule) for i in catalog.check("roads") if i.rule == "partition"]
    assert sorted(found) == [
        ("roads/Data/network/misc", "partition"),
        ("roads/Data/network/week=3", "partition"),
        ("roads/Data/network/year=2026", "partition"),
    ]


def test_check_schema(catalog):
    data = catalog.path / "roads" / "Data" / "network"
    write_parquet(data / "year=2026" / "week=2" / "data-0.parquet", {"id": ["a"]})
    (data / "year=2026" / "week=1" / "data-1.parquet").write_text("not parquet")
    found = {(i.path, i.rule) for i in catalog.check()}
    assert ("roads/Data/network/year=2026/week=2/data-0.parquet", "schema") in found
    assert (
        "roads/Data/network/year=2026/week=1/data-1.parquet",
        "unreadable",
    ) in found


def test_check_of_a_theme(catalog):
    catalog.create_theme("air")
    (catalog.path / "air" / "Data" / "x.csv").write_text("x")
    assert {i.theme for i in catalog.check("air")} == {"air"}


def test_dataset_check(catalog):
    data = catalog.path / "roads" / "Data" / "network"
    write_parquet(data / "year=2026" / "week=2" / "data-0.parquet", {"id": ["a"]})
    ds = catalog.dataset("roads/Data/network")
    issues = ds.check()
    assert issues and all(i.path.startswith("roads/Data/network") for i in issues)
    assert ("roads/Data/network/year=2026/week=2/data-0.parquet", "schema") in {
        (i.path, i.rule) for i in issues
    }
    assert [i for i in catalog.check() if i.path.startswith("roads/Data/network")] == (
        issues
    )


# --- writing files ------------------------------------------------------


def test_files_partition_key_named_edition(catalog):
    ds = catalog.create_dataset("roads", "data", "routes")
    for zone, edition in [("R93", "2026-03-15"), ("R93", "2025-12-15")]:
        write_parquet(ds.write_path(f"zone={zone}/edition={edition}/routes.parquet"))
    files = ds.files("*.parquet", where={"edition": "2026-03-15"})
    assert [f.parent.name for f in files] == ["edition=2026-03-15"]
    with pytest.raises(NotFoundError):
        ds.files(edition="2026-03-15")  # an edition folder, not a partition


def test_write_path(catalog):
    ds = catalog.create_dataset("roads", "data", "lanes")
    path = ds.write_path("year=2026/part-0.parquet")
    assert path == ds.path / "year=2026" / "part-0.parquet"
    assert path.parent.is_dir() and not path.exists()
    path.write_text("x")
    with pytest.raises(FileExistsError):
        ds.write_path("year=2026/part-0.parquet")
    assert ds.write_path("year=2026/part-0.parquet", overwrite=True) == path
    with pytest.raises(IsADirectoryError):
        ds.write_path("year=2026")
    with pytest.raises(ValueError, match="outside"):
        ds.write_path("../other.parquet")


def test_write_path_single_file(catalog):
    ds = catalog.dataset("roads", "sources", "loose.csv")
    with pytest.raises(ValueError, match="single file"):
        ds.write_path("x.csv")


def test_add_file(catalog, tmp_path):
    src = tmp_path / "raw.zip"
    src.write_text("raw")
    ds = catalog.dataset("roads", "sources", "bdtopo")
    dest = ds.add_file(src, edition="2026-09")
    assert dest == ds.path / "2026-09" / "raw.zip"
    assert ds.latest_edition() == "2026-09"
    with pytest.raises(FileExistsError):
        ds.add_file(src, edition="2026-09")
    src.write_text("new")
    assert ds.add_file(src, edition="2026-09", overwrite=True).read_text() == "new"
    assert ds.add_file(src) == ds.path / "raw.zip"
    with pytest.raises(ValueError, match="ISO"):
        ds.add_file(src, edition="septembre")
    with pytest.raises(FileNotFoundError):
        ds.add_file(tmp_path / "ghost.zip")
