"""Columns that identify something described elsewhere: a commune, an address.

The documentation of a column gives the type of its identifiers, in the metadata of
its Parquet field or in the ``columns`` key of ``metadata.yaml`` (see
provenancehelpers):

    columns:
      commune: {description: Commune, reference: commune, reference_edition: "2026"}

The column of the dataset that describes them, one row per identifier, has
``defines: commune`` instead. ``Dataset.write_snapshot()`` checks the values: their
format, for the types known here, and their presence in the Data datasets that
define this type. A type unknown here is any name defined by a dataset.
"""

import warnings
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .names import Category

if TYPE_CHECKING:
    from .dataset import Dataset

ARRONDISSEMENTS = {
    "13055": tuple(str(c) for c in range(13201, 13217)),
    "69123": tuple(str(c) for c in range(69381, 69390)),
    "75056": tuple(str(c) for c in range(75101, 75121)),
}
"""Municipal arrondissements of Marseille, Lyon and Paris, by commune."""

_CHILDREN = tuple(c for codes in ARRONDISSEMENTS.values() for c in codes)
_COMMUNE = r"(?:\d{5}|2[AB]\d{3})"
_COUNTRY = r"99\d{3}"  # INSEE codes of the foreign countries: 99138, Monaco


@dataclass(frozen=True)
class ReferenceType:
    """A type of identifier.

    Attributes:
        description (str): What is identified, and how.
        pattern (str): Regular expression of a whole identifier.
        width (int): Number of digits in a column of integers, which lose their
            leading zeros; None if the identifiers are never integers.
        prefix (str): Start of the identifiers, left out of a column of integers.
        level (str): Level of the geographic areas, to filter by zone, or None.
        excluded (tuple): Well-formed identifiers of another type.
        unset (str): Regular expression of the values that stand for no identifier,
            as the foreign countries for a commune, accepted and not looked for.
    """

    description: str
    pattern: str
    width: int | None = None
    prefix: str = ""
    level: str | None = None
    excluded: tuple[str, ...] = field(default=(), repr=False)
    unset: str | None = None


REFERENCE_TYPES = {
    "commune": ReferenceType(
        "INSEE code of a commune; Paris, Lyon and Marseille are whole (13055)",
        _COMMUNE,
        5,
        level="commune",
        unset=_COUNTRY,
        excluded=_CHILDREN,
    ),
    "commune_arrondissement": ReferenceType(
        "INSEE code of a commune, or of a municipal arrondissement for Paris, Lyon "
        "and Marseille (13201, never 13055)",
        _COMMUNE,
        5,
        level="commune",
        unset=_COUNTRY,
        excluded=tuple(ARRONDISSEMENTS),
    ),
    "commune_or_arrondissement": ReferenceType(
        "the two codings mixed: 13055 on some rows, 13201 on others",
        _COMMUNE,
        5,
        level="commune",
        unset=_COUNTRY,
    ),
    "department": ReferenceType(
        "INSEE code of a department", r"\d{2}|2[AB]|9[78]\d", 2, level="department"
    ),
    "region": ReferenceType(
        "INSEE code of a region", r"\d{2}|9[78]\d", 2, level="region"
    ),
    "epci": ReferenceType(
        "SIREN of an EPCI; CSZ or ZZZZZZZZZ without EPCI",
        r"\d{9}",
        9,
        level="epci",
        unset="CSZ|Z{9}",
    ),
    "iris": ReferenceType(
        "INSEE code of an IRIS (132010101); 13201_IND when it is not known",
        _COMMUNE + r"\d{4}",
        9,
        level="iris",
        unset=_COMMUNE + "_IND",
    ),
    "troncon_bdtopo": ReferenceType(
        "cleabs of a road section of the BD TOPO, or its digits as an integer",
        r"TRONROUT\d{16}",
        16,
        "TRONROUT",
    ),
    "batiment_bdtopo": ReferenceType(
        "cleabs of a building of the BD TOPO, or its digits as an integer",
        r"BATIMENT\d{16}",
        16,
        "BATIMENT",
    ),
    "batiment_rnb": ReferenceType(
        "identifier of a building in the RNB, without separators", r"[0-9A-Z]{12}"
    ),
    "voie_ban": ReferenceType(
        "identifier of a street in the BAN (13201_1234)", _COMMUNE + r"_[0-9A-Za-z]+"
    ),
    "adresse_ban": ReferenceType(
        "interoperability key of an address in the BAN (13201_1234_00012_bis)",
        _COMMUNE + r"_[0-9A-Za-z]+_\d{5}(?:_[0-9A-Za-z]+)*",
    ),
}
"""The types whose format is checked, by name."""

_COMMUNE_TYPES = tuple(k for k, v in REFERENCE_TYPES.items() if v.level == "commune")


class ReferenceCheckError(ValueError):
    """Identifiers that are not those declared; ``problems`` lists the messages."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__(
            "The columns do not have the declared identifiers ("
            + "; ".join(problems)
            + "); use allow_invalid_references=True to accept them."
        )


@dataclass(frozen=True)
class Reference:
    """The declaration of a column: ``reference`` or, if ``defines``, ``defines``."""

    type: str
    defines: bool
    edition: str | None

    @property
    def year(self) -> int | None:
        return int(self.edition[:4]) if self.edition else None


def references(columns: dict[str, dict]) -> dict[str, Reference]:
    """The columns of identifiers, from the documentation of the columns."""
    return {
        name: Reference(
            doc.get("defines") or doc["reference"],
            "defines" in doc,
            doc.get("reference_edition"),
        )
        for name, doc in columns.items()
        if "defines" in doc or "reference" in doc
    }


# --- values -------------------------------------------------------------------


def _values(path: Path, name: str, type_: str) -> Iterator[pa.Array]:
    """The identifiers of a column by row group, as text; a list gives its elements.

    Raises:
        TypeError: If the column has neither text nor integers.
    """
    known = REFERENCE_TYPES.get(type_)
    with pq.ParquetFile(path) as file:
        for i in range(file.num_row_groups):
            column = file.read_row_group(i, columns=[name])[name]
            while pa.types.is_list(column.type) or pa.types.is_large_list(column.type):
                column = pc.list_flatten(column)
            kind = column.type
            if pa.types.is_dictionary(kind):
                kind = kind.value_type
            text = column.cast(pa.string()) if _is_identifier(kind) else None
            if text is None:
                raise TypeError(f"{kind} instead of text or integers")
            if pa.types.is_integer(kind) and known is not None:
                if known.width is None:
                    raise TypeError(f"{kind} instead of text")
                text = pc.utf8_lpad(text, width=known.width, padding="0")
                text = pc.binary_join_element_wise(known.prefix, text, "")
            yield text.combine_chunks()


def _is_identifier(kind: pa.DataType) -> bool:
    return (
        pa.types.is_string(kind)
        or pa.types.is_large_string(kind)
        or pa.types.is_string_view(kind)
        or pa.types.is_integer(kind)
    )


def _distinct(chunks: list[pa.Array]) -> pa.Array:
    values = pc.unique(pa.chunked_array(chunks, pa.string()))
    return values.drop_null()


def _split(values: pa.Array, type_: str) -> tuple[pa.Array, pa.Array]:
    """The identifiers of a type, and the values that are not (without the unset)."""
    known = REFERENCE_TYPES.get(type_)
    if known is None:
        return values, values.slice(0, 0)
    if known.unset:
        unset = pc.match_substring_regex(values, f"^(?:{known.unset})$")
        values = values.filter(pc.invert(unset))
    wrong = pc.invert(pc.match_substring_regex(values, f"^(?:{known.pattern})$"))
    if known.excluded:
        excluded = pa.array(known.excluded, pa.string())
        wrong = pc.or_(wrong, pc.is_in(values, excluded))
    return values.filter(pc.invert(wrong)), values.filter(wrong)


# --- the datasets that define the types ----------------------------------------


class Definitions:
    """The columns of the Data datasets of a catalog that define a type.

    Read when first needed: the ``metadata.yaml`` and the footer of the first
    Parquet file of each dataset. A dataset that cannot be read is left out,
    ``Catalog.check()`` reports it.
    """

    def __init__(self, root: Path):
        self.root = root
        self._columns: dict[str, list[tuple[Dataset, str]]] | None = None

    def __contains__(self, type_: str) -> bool:
        return type_ in self._by_type()

    def _by_type(self) -> dict[str, list]:
        if self._columns is None:
            from .catalog import Catalog

            self._columns = {}
            for dataset in Catalog(self.root).datasets(category=Category.DATA):
                try:
                    columns = references(dataset.columns())
                except (ValueError, OSError, pa.ArrowException):
                    continue
                for name, reference in columns.items():
                    if reference.defines:
                        self._columns.setdefault(reference.type, []).append(
                            (dataset, name)
                        )
        return self._columns

    def values(self, reference: Reference) -> tuple[pa.Array | None, list[dict]]:
        """The identifiers that exist, and the datasets and editions they come from.

        The edition of the year of the reference, or the most recent one. None if no
        dataset defines the type.
        """
        types = [reference.type]
        if reference.type in _COMMUNE_TYPES:
            types = _COMMUNE_TYPES
        chunks, origins = [], []
        for type_ in types:
            for dataset, name in self._by_type().get(type_, []):
                editions = sorted(
                    {p["edition"] for p in dataset.partitions() if "edition" in p}
                )
                same = [e for e in editions if e[:4] == str(reference.year)]
                edition = (same or editions or [None])[-1]
                where = {} if edition is None else {"edition": edition}
                for path in dataset.files("*.parquet", where=where):
                    try:
                        chunks += _values(path, name, type_)
                    except (TypeError, KeyError):  # reported for that dataset
                        continue
                origins.append({"dataset": dataset.ref, "edition": edition})
        if not origins:
            return None, []
        values = _distinct(chunks)
        if types is _COMMUNE_TYPES:
            # a dataset of communes stands for their arrondissements
            present = set(values.to_pylist())
            nested = [c for p, codes in ARRONDISSEMENTS.items() if p in present
                      for c in codes]  # fmt: skip
            values = pa.concat_arrays([values, pa.array(nested, pa.string())])
        return values, origins


# --- check --------------------------------------------------------------------

EXAMPLES = 5
"""Number of wrong values given in the messages and the manifest."""


def verify(dataset: "Dataset", files: dict[Path, set[str]]) -> list[dict]:
    """Checks the columns of identifiers of a dataset, by reading their values.

    Args:
        dataset: The dataset.
        files: The Parquet files, with the names of their columns.

    Returns:
        One dict per column, written in the manifest: ``column``, ``type``,
        ``defines``, ``edition``, ``values`` (distinct), ``invalid`` (distinct values
        of another format or coding) and, for a reference, ``unknown`` (distinct
        values absent from ``datasets``), or for a definition ``nulls`` and
        ``duplicates``. ``invalid_examples`` and ``unknown_examples`` have some of
        these values, ``error`` the reason why the column could not be read.
    """
    declared = references(dataset.columns())
    definitions = Definitions(dataset.path.parents[2])
    result = []
    for name, reference in declared.items():
        paths = [f for f, names in files.items() if name in names]
        if not paths:
            continue
        entry = {"column": name, "type": reference.type, "defines": reference.defines}
        if reference.edition:
            entry["edition"] = reference.edition
        try:
            entry |= _verify(dataset, paths, name, reference, definitions)
        except TypeError as e:
            entry["error"] = str(e)
        result.append(entry)
    return result


def _verify(dataset, paths, name, reference, definitions) -> dict:
    entry = {}
    if reference.defines:
        # one row per identifier in each edition
        editions: dict = {}
        for path in paths:
            chunks = editions.setdefault(_edition(dataset, path), [])
            chunks += _values(path, name, reference.type)
        distinct = {k: _distinct(chunks) for k, chunks in editions.items()}
        nulls = sum(c.null_count for chunks in editions.values() for c in chunks)
        rows = sum(len(c) for chunks in editions.values() for c in chunks)
        values = _distinct(list(distinct.values()))
        entry["nulls"] = nulls
        entry["duplicates"] = rows - nulls - sum(map(len, distinct.values()))
    else:
        values = _distinct(
            [pc.unique(v) for p in paths for v in _values(p, name, reference.type)]
        )
    valid, invalid = _split(values, reference.type)
    entry |= {"values": len(values), "invalid": len(invalid)}
    if len(invalid):
        entry["invalid_examples"] = invalid.slice(0, EXAMPLES).to_pylist()
    if not reference.defines:
        existing, entry["datasets"] = definitions.values(reference)
        if existing is not None:
            unknown = valid.filter(pc.invert(pc.is_in(valid, existing)))
            entry["unknown"] = len(unknown)
            if len(unknown):
                entry["unknown_examples"] = unknown.slice(0, EXAMPLES).to_pylist()
    return entry


def _edition(dataset: "Dataset", path: Path) -> str | None:
    from .dataset import _partition_values, is_edition_name

    relative = path.relative_to(dataset.path)
    first = relative.parts[0]
    if len(relative.parts) > 1 and is_edition_name(first):
        return first
    return _partition_values(relative).get("edition")


def reference_problems(entry: dict) -> list[str]:
    """The errors of a column in the result of ``verify()``."""
    name, type_ = entry["column"], entry["type"]
    if "error" in entry:
        return [f"'{name}': {entry['error']}"]
    problems = []
    if entry["invalid"]:
        examples = entry["invalid_examples"]
        hint = ""
        if type_ == "commune" and set(examples) & set(_CHILDREN):
            hint = ", a municipal arrondissement"
        elif type_ == "commune_arrondissement" and set(examples) & set(ARRONDISSEMENTS):
            hint = ", a commune with arrondissements"
        problems.append(
            f"'{name}': {entry['invalid']} value(s) that are not of type {type_}, "
            f"as {', '.join(map(repr, examples))}{hint}"
        )
    if entry.get("nulls"):
        problems.append(f"'{name}' defines {type_}: {entry['nulls']} null(s)")
    if entry.get("duplicates"):
        problems.append(
            f"'{name}' defines {type_}: {entry['duplicates']} repeated value(s)"
        )
    return problems


def warn_unknown(entries: list[dict], *, stacklevel: int = 2) -> None:
    """Warns of the identifiers absent from the datasets that define them."""
    for entry in entries:
        if not entry.get("unknown"):
            continue
        origins = ", ".join(
            d["dataset"] + (f" ({d['edition']})" if d["edition"] else "")
            for d in entry["datasets"]
        )
        edition = f", codes of {entry['edition']}" if "edition" in entry else ""
        warnings.warn(
            f"'{entry['column']}' ({entry['type']}{edition}): {entry['unknown']} of "
            f"{entry['values']} values are not in {origins}, as "
            f"{', '.join(map(repr, entry['unknown_examples']))}.",
            stacklevel=stacklevel + 1,
        )
