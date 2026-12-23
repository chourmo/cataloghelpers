import unicodedata

import pytest

from cataloghelpers.catalog import Catalog, Category, config_path

NFC = unicodedata.normalize("NFC", "Périmètres")
NFD = unicodedata.normalize("NFD", "Périmètres")


def case_sensitive(path):
    """True if the file system of ``path`` distinguishes upper and lower case."""
    probe = path / "Probe"
    probe.mkdir()
    sensitive = not (path / "probe").exists()
    probe.rmdir()
    return sensitive


@pytest.fixture
def catalog(tmp_path):
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("roads")
    (cat.path / "roads" / "Data" / "a.csv").write_text("a")
    (cat.path / "roads" / "Data" / "b.parquet").write_text("b")
    return cat


# --- init ---------------------------------------------------------------


def test_init_creates_nested_directory(tmp_path):
    path = tmp_path / "x" / "y"
    Catalog(path, create=True)
    assert path.is_dir()


def test_init_rejects_missing_directory(tmp_path):
    path = tmp_path / "missing"
    with pytest.raises(FileNotFoundError, match="create=True"):
        Catalog(path)
    assert not path.exists()


def test_init_accepts_existing_directory(tmp_path):
    Catalog(tmp_path)  # must not raise


def test_init_rejects_file(tmp_path):
    f = tmp_path / "file.txt"
    f.write_text("")
    with pytest.raises(NotADirectoryError):
        Catalog(f)
    with pytest.raises(NotADirectoryError):
        Catalog(f, create=True)


# --- default ------------------------------------------------------------


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    """An empty configuration: no environment variable, no configuration file."""
    monkeypatch.delenv("CATALOGHELPERS_ROOT", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    return tmp_path / "config"


def test_config_path(config_home):
    assert config_path() == config_home / "cataloghelpers" / "config.toml"


def test_config_path_without_xdg(monkeypatch, tmp_path):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert config_path() == tmp_path / ".config" / "cataloghelpers" / "config.toml"


def test_default_from_environment(config_home, tmp_path, monkeypatch):
    monkeypatch.setenv("CATALOGHELPERS_ROOT", str(tmp_path))
    assert Catalog.default().path == tmp_path


def test_default_expands_home(config_home, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "Data").mkdir()
    monkeypatch.setenv("CATALOGHELPERS_ROOT", "~/Data")
    assert Catalog.default().path == tmp_path / "Data"


def write_config(config_home, text):
    path = config_home / "cataloghelpers" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_default_from_config_file(config_home, tmp_path):
    write_config(config_home, f'root = "{(tmp_path / "Data").as_posix()}"\n')
    (tmp_path / "Data").mkdir()
    assert Catalog.default().path == tmp_path / "Data"


def test_default_relative_to_config_file(config_home):
    config = write_config(config_home, 'root = "catalog"\n')
    cat = Catalog.default(create=True)
    assert cat.path == config.parent / "catalog"
    assert cat.path.is_dir()


def test_default_environment_before_config_file(config_home, tmp_path, monkeypatch):
    write_config(config_home, 'root = "catalog"\n')
    monkeypatch.setenv("CATALOGHELPERS_ROOT", str(tmp_path))
    assert Catalog.default().path == tmp_path


def test_default_empty_environment_uses_config_file(config_home, monkeypatch):
    config = write_config(config_home, 'root = "catalog"\n')
    monkeypatch.setenv("CATALOGHELPERS_ROOT", "")
    assert Catalog.default(create=True).path == config.parent / "catalog"


def test_default_missing_root(config_home, tmp_path, monkeypatch):
    monkeypatch.setenv("CATALOGHELPERS_ROOT", str(tmp_path / "missing"))
    with pytest.raises(FileNotFoundError):
        Catalog.default()


def test_default_not_configured(config_home):
    with pytest.raises(LookupError, match="CATALOGHELPERS_ROOT"):
        Catalog.default()


def test_default_config_file_without_root(config_home):
    write_config(config_home, "other = 1\n")
    with pytest.raises(LookupError):
        Catalog.default()


def test_default_config_root_not_a_string(config_home):
    write_config(config_home, "root = 1\n")
    with pytest.raises(ValueError, match="string"):
        Catalog.default()


# --- themes -------------------------------------------------------------


def test_themes_sorted_and_hidden_ignored(catalog):
    catalog.create_theme("air")
    (catalog.path / ".git").mkdir()
    (catalog.path / "_archive").mkdir()
    (catalog.path / "notes.txt").write_text("")
    assert catalog.themes() == ["air", "roads"]


def test_underscore_folder_is_not_a_theme(catalog):
    kept = catalog.path / "_archive" / "roads" / "Sources" / "old.csv"
    kept.parent.mkdir(parents=True)
    kept.write_text("")
    assert "_archive" not in catalog
    with pytest.raises(ValueError):
        catalog.get_theme_path("_archive")
    assert kept not in catalog.find("*.csv")
    assert all(not i.path.startswith("_archive") for i in catalog.check())
    assert all(row["theme"] != "_archive" for row in catalog.inventory())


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


@pytest.mark.parametrize("name", ["", ".hidden", "_archive", "a/b", ".."])
def test_create_theme_rejects_bad_names(catalog, name):
    with pytest.raises(ValueError):
        catalog.create_theme(name)


# --- names: Unicode normalization and case -----------------------------


@pytest.fixture
def accented(catalog):
    """A theme whose folder name is stored decomposed (NFD), as on OneDrive."""
    (catalog.path / NFD / "Data").mkdir(parents=True)
    (catalog.path / NFD / "Data" / "epci.parquet").write_text("e")
    return catalog


def test_themes_are_nfc(accented):
    assert accented.themes() == [NFC, "roads"]
    assert NFC in accented.themes()


@pytest.mark.parametrize("name", [NFC, NFD, NFC.upper(), NFC.lower()])
def test_theme_lookup_normalization_and_case(accented, name):
    assert name in accented
    path = accented.get_theme_path(name, "data")
    assert unicodedata.normalize("NFC", path.parent.name) == NFC
    assert [p.name for p in accented.list_files(name, "data")] == ["epci.parquet"]


def test_theme_lookup_keeps_accents(accented):
    assert "Perimetres" not in accented


def test_theme_lookup_case(catalog):
    assert "ROADS" in catalog
    assert catalog.get_theme_path("Roads") == catalog.path / "roads"


def test_create_theme_reuses_existing_folder(accented):
    assert accented.create_theme(NFC.upper()).name == NFD
    assert (accented.path / NFD / "Sources").is_dir()
    assert len(accented.themes()) == 2


def test_create_theme_is_nfc(catalog):
    path = catalog.create_theme(NFD)
    assert path.name == NFC


def test_category_folder_case(catalog):
    (catalog.path / "bare" / "data").mkdir(parents=True)
    assert catalog.get_theme_path("bare", "Data").name == "data"


def test_ambiguous_theme(catalog):
    if not case_sensitive(catalog.path):
        pytest.skip("needs a case-sensitive file system")
    (catalog.path / "Roads").mkdir()
    with pytest.raises(ValueError, match="ambiguous"):
        catalog.get_theme_path("roads")


def test_find_in_accented_theme(accented):
    assert [p.name for p in accented.find("*.parquet")] == [
        "epci.parquet",
        "b.parquet",
    ]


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


def test_add_file_creates_category_folder(catalog, tmp_path):
    (catalog.path / "bare").mkdir()
    src = tmp_path / "raw.csv"
    src.write_text("raw")
    assert catalog.add_file("bare", "sources", src).read_text() == "raw"


def test_find(catalog):
    catalog.create_theme("air")
    (catalog.path / "air" / "Sources" / "c.csv").write_text("c")
    names = sorted(p.name for p in catalog.find("*.csv"))
    assert names == ["a.csv", "c.csv"]


# --- write_path ---------------------------------------------------------


def test_write_path(catalog):
    path = catalog.write_path("roads", "data", "new.parquet")
    assert path == catalog.path / "roads" / "Data" / "new.parquet"
    assert not path.exists()


def test_write_path_creates_sub_folders(catalog):
    path = catalog.write_path("roads", "data", "2026/week=3/new.parquet")
    assert path.parent == catalog.path / "roads" / "Data" / "2026" / "week=3"
    assert path.parent.is_dir()


def test_write_path_creates_category_folder(catalog):
    (catalog.path / "bare").mkdir()
    path = catalog.write_path("bare", "sources", "raw.zip")
    assert path == catalog.path / "bare" / "Sources" / "raw.zip"
    assert path.parent.is_dir()


def test_write_path_real_theme_name(accented):
    path = accented.write_path(NFC.lower(), "data", "x.parquet")
    assert path.parent.parent.name == NFD


def test_write_path_existing_file(catalog):
    with pytest.raises(FileExistsError, match="overwrite=True"):
        catalog.write_path("roads", "data", "a.csv")
    path = catalog.write_path("roads", "data", "a.csv", overwrite=True)
    assert path.read_text() == "a"


def test_write_path_existing_folder(catalog):
    (catalog.path / "roads" / "Data" / "sub").mkdir()
    with pytest.raises(IsADirectoryError):
        catalog.write_path("roads", "data", "sub", overwrite=True)


@pytest.mark.parametrize("name", ["", ".", "../x.csv", "a/../../x.csv", "/tmp/x.csv"])
def test_write_path_rejects_outside(catalog, name):
    with pytest.raises(ValueError, match="outside"):
        catalog.write_path("roads", "data", name)


def test_write_path_requires_theme(catalog):
    with pytest.raises(ValueError, match="does not exist"):
        catalog.write_path("missing", "data", "x.csv")
    assert "missing" not in catalog
