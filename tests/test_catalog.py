import unicodedata

import pytest

from cataloghelpers import Catalog, Category, NotFoundError, config_path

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


def set_home(monkeypatch, path):
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("USERPROFILE", str(path))  # the home folder on Windows


def test_config_path(config_home):
    assert config_path() == config_home / "cataloghelpers" / "config.toml"


def test_config_path_without_xdg(monkeypatch, tmp_path):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    set_home(monkeypatch, tmp_path)
    assert config_path() == tmp_path / ".config" / "cataloghelpers" / "config.toml"


def test_default_from_environment(config_home, tmp_path, monkeypatch):
    monkeypatch.setenv("CATALOGHELPERS_ROOT", str(tmp_path))
    assert Catalog.default().path == tmp_path


def test_default_expands_home(config_home, tmp_path, monkeypatch):
    set_home(monkeypatch, tmp_path)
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
    with pytest.raises(NotFoundError):
        catalog.theme_path("_archive")
    assert kept not in catalog.find("*.csv")
    assert all(not i.path.startswith("_archive") for i in catalog.check())
    assert all(row["theme"] != "_archive" for row in catalog.inventory())


def test_contains(catalog):
    assert "roads" in catalog
    catalog.create_dataset("roads", "data", "network")
    assert "roads/data/network" in catalog
    assert "roads/Data/a.csv" in catalog
    assert "roads/data/missing" not in catalog
    assert "missing/data/network" not in catalog
    assert "roads/data" not in catalog
    assert "roads/other/network" not in catalog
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
    path = accented.theme_path(name, "data")
    assert unicodedata.normalize("NFC", path.parent.name) == NFC
    assert [p.name for p in path.iterdir()] == ["epci.parquet"]


def test_theme_lookup_keeps_accents(accented):
    assert "Perimetres" not in accented


def test_theme_lookup_case(catalog):
    assert "ROADS" in catalog
    assert catalog.theme_path("Roads") == catalog.path / "roads"


def test_create_theme_reuses_existing_folder(accented):
    assert accented.create_theme(NFC.upper()).name == NFD
    assert (accented.path / NFD / "Sources").is_dir()
    assert len(accented.themes()) == 2


def test_create_theme_is_nfc(catalog):
    path = catalog.create_theme(NFD)
    assert path.name == NFC


def test_category_folder_case(catalog):
    (catalog.path / "bare" / "data").mkdir(parents=True)
    assert catalog.theme_path("bare", "Data").name == "data"


def test_ambiguous_theme(catalog):
    if not case_sensitive(catalog.path):
        pytest.skip("needs a case-sensitive file system")
    (catalog.path / "Roads").mkdir()
    with pytest.raises(ValueError, match="ambiguous"):
        catalog.theme_path("roads")


def test_find_in_accented_theme(accented):
    assert [p.name for p in accented.find("*.parquet")] == [
        "epci.parquet",
        "b.parquet",
    ]


# --- theme_path -----------------------------------------------------


def test_theme_path_without_category(catalog):
    assert catalog.theme_path("roads") == catalog.path / "roads"


@pytest.mark.parametrize("category", ["data", "DATA", "Data", Category.DATA])
def test_theme_path_category_case_insensitive(catalog, category):
    assert catalog.theme_path("roads", category) == catalog.path / "roads" / "Data"


def test_theme_path_unknown_theme(catalog):
    with pytest.raises(NotFoundError, match="does not exist"):
        catalog.theme_path("missing")


def test_theme_path_invalid_category(catalog):
    with pytest.raises(ValueError, match="not valid"):
        catalog.theme_path("roads", "other")


def test_theme_path_missing_category_folder(catalog):
    (catalog.path / "bare").mkdir()
    with pytest.raises(NotFoundError, match="Sources"):
        catalog.theme_path("bare", "sources")


# --- files --------------------------------------------------------------


def test_find(catalog):
    catalog.create_theme("air")
    (catalog.path / "air" / "Sources" / "c.csv").write_text("c")
    names = sorted(p.name for p in catalog.find("*.csv"))
    assert names == ["a.csv", "c.csv"]


def test_find_ignores_hidden(catalog):
    data = catalog.path / "roads" / "Data"
    for hidden in ("_manifest/000001-0a1b2c3d.json", ".cache/x.json", "_old.json"):
        (data / hidden).parent.mkdir(parents=True, exist_ok=True)
        (data / hidden).write_text("{}")
    (data / "network").mkdir()
    (data / "network" / "kept.json").write_text("{}")
    assert [p.name for p in catalog.find("*.json")] == ["kept.json"]


# --- datasets by reference and summary ----------------------------------


def test_dataset_by_reference(catalog):
    ds = catalog.create_dataset("roads", "data", "network")
    assert catalog.dataset("roads/data/network") == ds
    assert catalog.dataset("ROADS/Data/Network").path == ds.path
    assert ds.ref == "roads/Data/network"
    assert catalog.dataset(ds.ref) == ds


@pytest.mark.parametrize("args", [("roads/data",), ("roads", "data"), ("a/b/c/d",)])
def test_dataset_bad_reference(catalog, args):
    with pytest.raises(ValueError):
        catalog.dataset(*args)


def test_datasets(catalog):
    catalog.create_theme("air")
    catalog.create_dataset("air", "sources", "stations")
    catalog.create_dataset("roads", "sources", "bdtopo")
    refs = [d.ref for d in catalog.datasets()]
    assert refs == [
        "air/Sources/stations",
        "roads/Sources/bdtopo",
        "roads/Data/a.csv",
        "roads/Data/b.parquet",
    ]
    assert [d.ref for d in catalog.datasets("roads")] == refs[1:]
    assert [d.ref for d in catalog.datasets(category="sources")] == refs[:2]
    assert [d.ref for d in catalog.datasets("roads", "data")] == refs[2:]
    with pytest.raises(NotFoundError):
        catalog.datasets("missing")


def test_options_are_keywords(catalog):
    with pytest.raises(TypeError):
        Catalog(catalog.path, True)
    with pytest.raises(TypeError):
        catalog.purge("roads", True)


def test_summary(catalog):
    ds = catalog.create_dataset("roads", "sources", "bdtopo")
    ds.add_file(catalog.path / "roads" / "Data" / "a.csv", edition="2026-03")
    (ds.path / "metadata.yaml").write_text(
        "metadata_version: 1\ntitle: BD TOPO\ndescription: >\n  Roads of France."
        " Second sentence.\nlicense: etalab-2.0\nnotes: Check the dates.\n"
    )
    text = catalog.summary()
    assert text.startswith("# Catalog summary")
    assert "## `roads/Sources/bdtopo` — BD TOPO" in text
    assert "Roads of France.\n" in text and "Second sentence" not in text
    assert "1 edition (2026-03)" in text
    assert "- Notes: Check the dates." in text
    assert "## `roads/Data/a.csv`" in text
    assert "single file" in text


# --- write_path -------------------------------------------------------


def test_write_path_real_theme_name(accented):
    ds = accented.create_dataset(NFC.lower(), "data", "zones")
    path = ds.write_path("x.parquet")
    assert path.parent.parent.parent.name == NFD


@pytest.mark.parametrize("name", ["", ".", "../x.csv", "a/../../x.csv", "/tmp/x.csv"])
def test_write_path_rejects_outside(catalog, name):
    ds = catalog.create_dataset("roads", "data", "network")
    with pytest.raises(ValueError, match="outside"):
        ds.write_path(name)
