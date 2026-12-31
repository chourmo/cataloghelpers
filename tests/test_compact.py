"""Sources kept as zip archives: Dataset.compact() and Dataset.unzipped()."""

import os
import zipfile

import pytest

from cataloghelpers import Catalog, NotFoundError
from cataloghelpers import archive as archive_module

META = """\
metadata_version: 1
title: Source
description: A source.
license: etalab-2.0
documentation: [notes.csv]
"""
CSV = b"id;name\n" + b"1;a\n" * 1000


@pytest.fixture
def catalog(tmp_path):
    cat = Catalog(tmp_path / "catalog", create=True)
    cat.create_theme("Trips")
    trips = cat.create_dataset("Trips", "sources", "trips")
    trips.metadata_path.write_text(META, encoding="utf-8")
    (trips.path / "notes.csv").write_bytes(b"documentation")
    for edition in ["2026-01", "2026-02"]:
        folder = trips.new_edition(edition)
        (folder / f"{edition}.csv").write_bytes(CSV + edition.encode())
        (folder / "scan.tif").write_bytes(b"tif")
    return cat


@pytest.fixture
def trips(catalog):
    return catalog.dataset("Trips", "sources", "trips")


def names(paths):
    return [p.name for p in paths]


def tree(dataset):
    return sorted(
        p.relative_to(dataset.path).as_posix()
        for p in dataset.path.rglob("*")
        if p.is_file()
    )


def test_compact_is_a_dry_run_by_default(trips):
    before = tree(trips)
    assert names(trips.compact()) == ["2026-01.csv", "2026-02.csv"]
    assert tree(trips) == before


def test_compact(trips):
    os.utime(trips.path / "2026-01/2026-01.csv", (1e9, 1e9))
    assert names(trips.compact(apply=True)) == ["2026-01.csv", "2026-02.csv"]
    assert tree(trips) == [
        "2026-01/2026-01.csv.zip",
        "2026-01/scan.tif",
        "2026-02/2026-02.csv.zip",
        "2026-02/scan.tif",
        "metadata.yaml",
        "notes.csv",
    ]
    archive = trips.path / "2026-01/2026-01.csv.zip"
    with zipfile.ZipFile(archive) as z:
        assert z.namelist() == ["2026-01.csv"]
        assert z.read("2026-01.csv") == CSV + b"2026-01"
    assert archive.stat().st_size < len(CSV) / 5
    assert archive.stat().st_mtime == 1e9
    assert trips.editions() == ["2026-01", "2026-02"]
    assert trips.compact(apply=True) == []


def test_compact_one_edition_or_pattern(trips):
    assert names(trips.compact(edition="2026-02")) == ["2026-02.csv"]
    assert names(trips.compact("2026-01*")) == ["2026-01.csv"]
    assert trips.compact("*.gpkg") == []
    with pytest.raises(NotFoundError):
        trips.compact(edition="2020")


def test_compact_only_sources_folders(catalog):
    data = catalog.create_dataset("Trips", "data", "trips")
    with pytest.raises(ValueError, match="Sources"):
        data.compact()
    single = catalog.theme_path("Trips", "sources") / "single.csv"
    single.write_bytes(CSV)
    with pytest.raises(ValueError, match="Sources"):
        catalog.dataset("Trips", "sources", "single.csv").compact()


def test_compact_catalog(catalog):
    (catalog.theme_path("Trips", "sources") / "single.csv").write_bytes(CSV)
    broken = catalog.create_dataset("Trips", "sources", "broken")
    broken.metadata_path.write_text("title: [", encoding="utf-8")
    broken.write_path("a.csv").write_bytes(CSV)
    assert names(catalog.compact()) == ["2026-01.csv", "2026-02.csv"]
    assert len(catalog.compact("Trips", apply=True)) == 2
    assert catalog.compact() == []


def test_shapefile_is_one_archive(catalog):
    ds = catalog.create_dataset("Trips", "sources", "shapes")
    for name in [
        "a.shp",
        "a.shx",
        "a.dbf",
        "a.prj",
        "a.qml",
        "b.dbf",
        "A2.SHP",
        "A2.DBF",
    ]:
        ds.write_path(name).write_bytes(name.encode())
    # Windows orders and matches names without case
    assert set(names(ds.compact(apply=True))) == {"A2.SHP", "a.shp", "b.dbf"}
    assert set(tree(ds)) == {"A2.SHP.zip", "a.qml", "a.shp.zip", "b.dbf.zip"}
    with ds.unzipped("a.shp") as files:
        assert names(files) == ["a.shp"]
        assert files[0].with_suffix(".dbf").read_bytes() == b"a.dbf"


@pytest.mark.parametrize("journal", ["-wal", "-journal"])
def test_open_geopackage_is_refused(catalog, journal):
    ds = catalog.create_dataset("Trips", "sources", "roads")
    ds.write_path("a.csv").write_bytes(CSV)
    ds.write_path("roads.gpkg").write_bytes(b"x")
    ds.write_path(f"roads.gpkg{journal}").write_bytes(b"x")
    with pytest.raises(ValueError, match="open in another program"):
        ds.compact(apply=True)
    assert "a.csv" in tree(ds)


def test_interrupted_compaction_resumes(trips):
    file = trips.path / "2026-01/2026-01.csv"
    archive = file.with_name("2026-01.csv.zip")
    with zipfile.ZipFile(archive, "w") as z:
        z.write(file, file.name)
    trips.compact(apply=True)
    assert not file.exists() and archive.exists()


@pytest.mark.parametrize("content", [b"not a zip", None])
def test_other_archive_is_never_replaced(trips, content):
    file = trips.path / "2026-01/2026-01.csv"
    archive = file.with_name("2026-01.csv.zip")
    if content is None:
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("2026-01.csv", CSV)  # one byte range missing
        content = archive.read_bytes()
    else:
        archive.write_bytes(content)
    with pytest.raises(FileExistsError):
        trips.compact(apply=True)
    assert file.exists() and archive.read_bytes() == content


def test_damaged_archive_keeps_the_file(trips, monkeypatch):
    monkeypatch.setattr(archive_module, "_same_content", lambda *a: False)
    before = tree(trips)
    with pytest.raises(OSError, match="is kept"):
        trips.compact(apply=True)
    assert tree(trips) == before


def test_unzipped_is_the_same_before_and_after(trips):
    def read():
        with trips.unzipped("*.csv", edition="2026-02") as files:
            return [(f.name, f.read_bytes()) for f in files]

    before = read()
    assert before == [("2026-02.csv", CSV + b"2026-02")]
    trips.compact(apply=True)
    assert read() == before


def test_unzipped_files_are_temporary(trips, tmp_path):
    trips.compact("2026-01.csv", apply=True)
    room = tmp_path / "room"
    room.mkdir()
    with trips.unzipped("2026-*.csv", folder=room) as files:
        assert names(files) == ["2026-01.csv", "2026-02.csv"]
        assert files[0].is_relative_to(room)
        assert files[1].is_relative_to(trips.path)  # not zipped: the file itself
    assert list(room.iterdir()) == []
    assert (trips.path / "2026-02/2026-02.csv").exists()


def test_unzipped_keeps_the_date(trips):
    os.utime(trips.path / "2026-01/2026-01.csv", (1e9, 1e9))
    trips.compact(apply=True)
    with trips.unzipped("2026-01.csv") as (file,):
        assert file.stat().st_mtime == 1e9


def test_unzipped_downloaded_archives(catalog):
    ds = catalog.create_dataset("Trips", "sources", "gtfs")
    for name in ["a.zip", "b.ZIP"]:
        with zipfile.ZipFile(ds.write_path(name), "w") as z:
            z.writestr("stops.txt", name)
            z.writestr("dir/trips.txt", name)
            z.writestr("__MACOSX/._stops.txt", "")
    with ds.unzipped("stops.txt") as files:
        assert [f.read_text() for f in files] == ["a.zip", "b.ZIP"]
    with ds.unzipped() as files:
        assert len(files) == 4
    with ds.unzipped("a.zip") as files:  # the archive itself
        assert files == [ds.path / "a.zip"]


def test_unzipped_single_file_and_errors(catalog, trips):
    path = catalog.theme_path("Trips", "sources") / "zones.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("zones.csv", "a")
        z.writestr("../../evil.csv", "b")
    with catalog.dataset("Trips", "sources", "zones.zip").unzipped("*.csv") as files:
        folder = files[0].parents[1]
        assert all(f.is_relative_to(folder) for f in files)
    with pytest.raises(NotFoundError):
        trips.unzipped(edition="2020")


def test_snapshot_after_compaction(trips):
    trips.write_snapshot()
    trips.compact(apply=True)
    changes = trips.changes()
    assert "2026-01/2026-01.csv.zip" in changes["added"]
    assert "2026-01/2026-01.csv" in changes["removed"]
    trips.write_snapshot()
    assert trips.check() == []
