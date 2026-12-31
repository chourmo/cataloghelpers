"""Limiting a table without geometry to a zone, by its columns of area codes.

These columns are the references to communes, departments, regions, EPCI and IRIS
in the documentation of the columns (see ``references.py``): the same code has
another name in each dataset, it is declared and never guessed.
"""

import warnings

from .references import ARRONDISSEMENTS, REFERENCE_TYPES, references

LEVELS = {t.level: t.width for t in REFERENCE_TYPES.values() if t.level}
"""Levels of the zones, and the length of their codes (3 for the overseas
departments)."""

_CHILDREN = {c for codes in ARRONDISSEMENTS.values() for c in codes}


def area_columns(columns: dict[str, dict]) -> dict[str, dict]:
    """The columns of area codes, from the documentation of the columns.

    Returns ``{column: {type, level, year}}``; the year is None if not declared.
    """
    return {
        name: {"type": r.type, "level": known.level, "year": r.year}
        for name, r in references(columns).items()
        if (known := REFERENCE_TYPES.get(r.type)) is not None and known.level
    }


def with_arrondissements(codes) -> tuple[str, ...]:
    """Commune codes, and those of the arrondissements of the communes given."""
    result = [c for code in codes for c in (code, *ARRONDISSEMENTS.get(code, ()))]
    return tuple(dict.fromkeys(result))


def area_filter(
    columns: dict[str, dict], codes: dict[str, tuple], year=None, *, warn: bool = True
):
    """A pyarrow expression keeping the rows of some areas, None if the columns
    cannot tell.

    A row is kept when one of its columns is in the areas. A commune or IRIS
    column is also compared with communes and departments by the start of its code.

    Args:
        columns: See ``area_columns()``.
        codes: Codes of the areas by level: the same areas at each level.
        year: Year of the codes of the areas.
        warn: Warns when some rows may be missing.
    """
    result = None
    for name, spec in columns.items():
        keep = _column_filter(name, spec, codes, warn)
        if keep is None:
            continue
        if warn and year is not None and spec["year"] not in (None, year):
            warnings.warn(
                f"'{name}' has the codes of {spec['year']}, the zone those of "
                f"{year}: the rows of the communes merged or split between these "
                "years may be missing.",
                stacklevel=2,
            )
        result = keep if result is None else result | keep
    return result


def _column_filter(name: str, spec: dict, codes: dict[str, tuple], warn: bool):
    import pyarrow as pa
    import pyarrow.compute as pc

    level = spec["level"]
    text = pc.utf8_lpad(
        pc.field(name).cast(pa.string()), width=LEVELS[level], padding="0"
    )

    def among(value, wanted):
        return value.isin(pa.array(wanted, pa.string()))

    if level in ("commune", "iris") and "commune" in codes:
        wanted = codes["commune"]
        alone = [
            c
            for c in wanted
            if c in _CHILDREN
            and not any(c in ARRONDISSEMENTS.get(p, ()) for p in wanted)
        ]
        if alone and level == "commune":
            if spec["type"] == "commune":
                return None
            if warn and spec["type"] == "commune_or_arrondissement":
                warnings.warn(
                    f"'{name}' may code some rows with the commune and not the "
                    f"arrondissement: they are not in {', '.join(alone)}.",
                    stacklevel=3,
                )
        start = text if level == "commune" else pc.utf8_slice_codeunits(text, 0, 5)
        return among(start, with_arrondissements(wanted))
    if level in codes:
        return among(text, codes[level])
    if level in ("commune", "iris") and "department" in codes:
        result = None
        for length in sorted({len(c) for c in codes["department"]}):
            wanted = [c for c in codes["department"] if len(c) == length]
            keep = among(pc.utf8_slice_codeunits(text, 0, length), wanted)
            result = keep if result is None else result | keep
        return result
    return None
