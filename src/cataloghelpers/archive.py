"""Source files kept in zip archives: compaction, and reading."""

import os
import tempfile
import time
import unicodedata
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePath, PurePosixPath

from .names import CATALOG_FILES, is_visible

COMPACT_FORMATS = frozenset(
    {
        ".asc",
        ".csv",
        ".dbf",
        ".geojson",
        ".gml",
        ".gpkg",
        ".json",
        ".kml",
        ".mif",
        ".shp",
        ".sqlite",
        ".tab",
        ".tsv",
        ".xyz",
    }
)
"""Formats zipped by ``Dataset.compact()``: those that are not compressed."""

COMPANIONS = {
    ".shp": (
        ".cpg",
        ".dbf",
        ".prj",
        ".qix",
        ".qpj",
        ".sbn",
        ".sbx",
        ".shp.xml",
        ".shx",
    ),
    ".tab": (".dat", ".id", ".ind", ".map"),
    ".mif": (".mid",),
}
"""Files zipped with the main file of a format, by format."""

_CHUNK = 1 << 20


def zip_path(path: Path) -> Path:
    """The archive of a file: ``roads.csv`` → ``roads.csv.zip``."""
    return path.with_name(path.name + ".zip")


def compact_groups(files: list[Path], excluded: set[Path]) -> dict[Path, list[Path]]:
    """The files to zip together, by main file.

    Raises:
        ValueError: If a database has pending changes in a journal beside it.
    """
    by_folder: dict[Path, dict[str, Path]] = {}
    for f in files:
        by_folder.setdefault(f.parent, {})[f.name.lower()] = f

    groups = {}
    taken = set()
    # .dbf last: it is a file of its own only without a .shp
    for f in sorted(files, key=lambda f: (f.suffix.lower() == ".dbf", f)):
        suffix = f.suffix.lower()
        if suffix not in COMPACT_FORMATS or f in taken or f in excluded:
            continue
        if f.name in CATALOG_FILES:
            continue
        siblings = by_folder[f.parent]
        for journal in ("-wal", "-journal"):
            if f.name.lower() + journal in siblings:
                raise ValueError(
                    f"'{f}' is open in another program, or was not closed "
                    f"properly ({f.name}{journal} exists): close it first."
                )
        stem = f.name.lower().removesuffix(suffix)
        companions = [
            siblings[stem + s]
            for s in COMPANIONS.get(suffix, ())
            if stem + s in siblings
        ]
        taken.update(companions)
        groups[f] = [f, *companions]
    return dict(sorted(groups.items()))


def _member_name(path: Path) -> str:
    return unicodedata.normalize("NFC", path.name)


def _same_content(archive: Path, files: list[Path]) -> bool:
    """True if the archive holds these files and nothing else, byte for byte."""
    try:
        with zipfile.ZipFile(archive) as z:
            if sorted(z.namelist()) != sorted(_member_name(f) for f in files):
                return False
            for f in files:
                with z.open(_member_name(f)) as member, f.open("rb") as original:
                    while True:
                        chunk = original.read(_CHUNK)
                        if member.read(_CHUNK) != chunk:
                            return False
                        if not chunk:
                            break
    except zipfile.BadZipFile:
        return False
    return True


def compact_files(main: Path, files: list[Path]) -> Path:
    """Replaces files by their archive, once it is read again and compared.

    Raises:
        FileExistsError: If the archive exists with another content.
        OSError: If the archive read again differs from the files, which are kept.
    """
    dest = zip_path(main)
    if dest.exists():
        # an interrupted compaction: archive written, files not yet deleted
        if not _same_content(dest, files):
            raise FileExistsError(f"'{dest}' already exists with another content.")
    else:
        tmp = dest.with_name(f".{dest.name}.tmp")
        try:
            with tmp.open("wb") as raw:
                with zipfile.ZipFile(
                    raw, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False
                ) as z:
                    for f in files:
                        z.write(f, _member_name(f))
                raw.flush()
                os.fsync(raw.fileno())
            if not _same_content(tmp, files):
                raise OSError(
                    f"The archive of '{main}' differs from the file, which is kept."
                )
            # the date orders the files of a cache, see purge()
            modified = max(f.stat().st_mtime_ns for f in files)
            os.utime(tmp, ns=(modified, modified))
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)
    for f in files:
        f.unlink()
    return dest


def _is_archive(path: Path) -> bool:
    return path.suffix.lower() == ".zip"


def _wanted(z: zipfile.ZipFile, folder: PurePath, pattern: str) -> dict[str, list[str]]:
    """Members matching the pattern, each with the files of the same name."""
    names = [
        n
        for n in z.namelist()
        if not n.endswith("/") and all(is_visible(p) for p in PurePosixPath(n).parts)
    ]
    wanted = {}
    for name in names:
        if (folder / name).match(pattern):
            stem = str(PurePosixPath(name).with_suffix("")) + "."
            wanted[name] = [n for n in names if n == name or n.startswith(stem)]
    return wanted


def _extract(z: zipfile.ZipFile, name: str, dest: Path) -> Path:
    """Extracts a member, with its date (``ZipFile.extract`` gives the current one)."""
    path = Path(z.extract(name, dest))
    modified = time.mktime((*z.getinfo(name).date_time, 0, 0, -1))
    os.utime(path, (modified, modified))
    return path


@contextmanager
def unzipped(
    root: Path, files: list[Path], pattern: str, folder: str | os.PathLike | None
) -> Iterator[list[Path]]:
    """See ``Dataset.unzipped()``; ``files`` are all the files to look into."""
    keep_archives = pattern.lower().endswith(".zip")
    with tempfile.TemporaryDirectory(prefix="cataloghelpers-", dir=folder) as tmp:
        found = []
        for f in files:
            relative = f.relative_to(root)
            if keep_archives or not _is_archive(f):
                if relative.match(pattern):
                    found.append(((relative.parent, relative.name), f))
                continue
            # a folder per archive: several may hold the same names
            dest = Path(tmp) / relative
            with zipfile.ZipFile(f) as z:
                extracted: dict[str, Path] = {}
                for name, together in _wanted(z, relative.parent, pattern).items():
                    for n in together:
                        if n not in extracted:
                            extracted[n] = _extract(z, n, dest)
                    found.append(((relative.parent, name), extracted[name]))
        yield [path for _, path in sorted(found)]
