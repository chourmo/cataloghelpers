import pytest

from cataloghelpers.catalog import Catalog, Category


@pytest.fixture
def catalog(tmp_path):
    cat = Catalog(tmp_path / "catalog")
    cat.create_theme("roads")
    (cat.path / "roads" / "Data" / "a.csv").write_text("a")
    (cat.path / "roads" / "Data" / "b.parquet").write_text("b")
    return cat


# --- init ---------------------------------------------------------------


def test_init_creates_nested_directory(tmp_path):
    path = tmp_path / "x" / "y"
    Catalog(path)
    assert path.is_dir()


def test_init_accepts_existing_directory(tmp_path):
    Catalog(tmp_path)  # must not raise


def test_init_rejects_file(tmp_path):
    f = tmp_path / "file.txt"
    f.write_text("")
    with pytest.raises(FileExistsError):
        Catalog(f)


# --- themes -------------------------------------------------------------


def test_themes_sorted_and_hidden_ignored(catalog):
    catalog.create_theme("air")
    (catalog.path / ".git").mkdir()
    (catalog.path / "notes.txt").write_text("")
    assert catalog.themes() == ["air", "roads"]


def test_contains(catalog):
    assert "roads" in catalog
    assert "missing" not in catalog
    assert ".." not in catalog


def test_repr(catalog):
    assert "roads" in repr(catalog)


def test_create_theme_is_idempotent(catalog):
    path = catalog.create_theme("roads")
    assert (path / "Sources").is_dir()
    assert (path / "Data" / "a.csv").exists()


@pytest.mark.parametrize("name", ["", ".hidden", "a/b", ".."])
def test_create_theme_rejects_bad_names(catalog, name):
    with pytest.raises(ValueError):
        catalog.create_theme(name)


# --- get_theme_path -----------------------------------------------------


def test_get_theme_path_without_category(catalog):
    assert catalog.get_theme_path("roads") == catalog.path / "roads"


@pytest.mark.parametrize("category", ["data", "DATA", "Data", Category.DATA])
def test_get_theme_path_category_case_insensitive(catalog, category):
    assert catalog.get_theme_path("roads", category) == catalog.path / "roads" / "Data"


def test_get_theme_path_unknown_theme(catalog):
    with pytest.raises(ValueError, match="does not exist"):
        catalog.get_theme_path("missing")


def test_get_theme_path_invalid_category(catalog):
    with pytest.raises(ValueError, match="not valid"):
        catalog.get_theme_path("roads", "other")


def test_get_theme_path_missing_category_folder(catalog):
    (catalog.path / "bare").mkdir()
    with pytest.raises(FileNotFoundError, match="Sources"):
        catalog.get_theme_path("bare", "sources")


# --- files --------------------------------------------------------------


def test_list_files(catalog):
    names = [p.name for p in catalog.list_files("roads", "data")]
    assert names == ["a.csv", "b.parquet"]
    assert [p.name for p in catalog.list_files("roads", "data", "*.csv")] == ["a.csv"]
    assert catalog.list_files("roads", "sources") == []


def test_get_file(catalog):
    p = catalog.get_file("roads", "data", "a.csv")
    assert p.read_text() == "a"


def test_get_file_missing(catalog):
    with pytest.raises(FileNotFoundError):
        catalog.get_file("roads", "data", "nope.csv")


def test_get_file_rejects_directory(catalog):
    (catalog.path / "roads" / "Data" / "sub").mkdir()
    with pytest.raises(FileNotFoundError):
        catalog.get_file("roads", "data", "sub")


def test_get_file_blocks_path_traversal(catalog, tmp_path):
    (tmp_path / "secret.txt").write_text("secret")
    with pytest.raises(ValueError, match="outside"):
        catalog.get_file("roads", "data", "../../../secret.txt")


def test_add_file(catalog, tmp_path):
    src = tmp_path / "new.csv"
    src.write_text("new")
    dest = catalog.add_file("roads", "sources", src)
    assert dest == catalog.path / "roads" / "Sources" / "new.csv"
    assert dest.read_text() == "new"


def test_add_file_overwrite(catalog, tmp_path):
    src = tmp_path / "a.csv"
    src.write_text("updated")
    with pytest.raises(FileExistsError):
        catalog.add_file("roads", "data", src)
    catalog.add_file("roads", "data", src, overwrite=True)
    assert catalog.get_file("roads", "data", "a.csv").read_text() == "updated"


def test_add_file_missing_source(catalog, tmp_path):
    with pytest.raises(FileNotFoundError):
        catalog.add_file("roads", "data", tmp_path / "ghost.csv")


def test_find(catalog):
    catalog.create_theme("air")
    (catalog.path / "air" / "Sources" / "c.csv").write_text("c")
    names = sorted(p.name for p in catalog.find("*.csv"))
    assert names == ["a.csv", "c.csv"]
