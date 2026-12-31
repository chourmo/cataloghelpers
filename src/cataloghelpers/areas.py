"""Columns of a dataset holding the code of a geographic area.

The ``area_columns`` key of ``metadata.yaml`` declares them, by column name:

    area_columns:
      commune_gauche: {level: commune, vintage: 2026}
      commune_droite: {level: commune, vintage: 2026}

The same code has another name in each dataset: it is declared, never guessed.
Codes are those of the French official geographic code (COG); ``vintage`` is its
year.
"""

LEVELS = {"commune": 5, "department": 2, "epci": 9, "iris": 9}
"""Levels of an area column, and the length of their codes (3 for the overseas
departments)."""

DISTRICTS = {
    "13055": tuple(str(c) for c in range(13201, 13217)),
    "69123": tuple(str(c) for c in range(69381, 69390)),
    "75056": tuple(str(c) for c in range(75101, 75121)),
}
"""Municipal districts (arrondissements) of Marseille, Lyon and Paris: datasets
use the code of the commune, of its districts, or both."""


def validate_area_columns(value) -> list[str]:
    """Returns the problems of an ``area_columns`` metadata value."""
    message = (
        f"'area_columns' must map columns to {{level: {'|'.join(LEVELS)}, "
        "vintage: year}"
    )
    if not isinstance(value, dict) or not value:
        return [message]
    problems = []
    for name, spec in value.items():
        if (
            not isinstance(name, str)
            or not isinstance(spec, dict)
            or not set(spec) <= {"level", "vintage"}
            or spec.get("level") not in LEVELS
        ):
            problems.append(f"{message} ('{name}')")
        elif "vintage" in spec and type(spec["vintage"]) is not int:
            problems.append(f"'area_columns' '{name}': vintage must be a year")
    return problems


def area_columns(data: dict | None) -> dict[str, str]:
    """Returns ``{column: level}`` from a valid metadata dict."""
    return {k: v["level"] for k, v in ((data or {}).get("area_columns") or {}).items()}


def with_districts(level: str, codes) -> tuple[str, ...]:
    """The codes, and those of the districts of the communes that have some."""
    if level != "commune":
        return tuple(codes)
    return tuple(dict.fromkeys(c for code in codes for c in (code, *_districts(code))))


def _districts(code: str) -> tuple[str, ...]:
    return DISTRICTS.get(code, ())


def area_filter(columns: dict[str, str], level: str, codes):
    """A pyarrow expression keeping the rows of some areas, None if the columns
    cannot tell.

    A row is kept when one of its columns is in the areas. A commune or IRIS
    column is compared with communes and departments by the start of its code.
    """
    import pyarrow as pa
    import pyarrow.compute as pc

    codes = with_districts(level, codes)
    finer = {
        "department": ("department", "commune", "iris"),
        "commune": ("commune", "iris"),
    }.get(level, (level,))
    result = None
    for name, column_level in columns.items():
        if column_level not in finer:
            continue
        text = pc.utf8_lpad(
            pc.field(name).cast(pa.string()), width=LEVELS[column_level], padding="0"
        )
        for length in sorted({len(c) for c in codes}):
            wanted = pa.array([c for c in codes if len(c) == length], pa.string())
            start = pc.utf8_slice_codeunits(text, 0, length)
            if column_level == level:
                start = text
            keep = start.isin(wanted)
            result = keep if result is None else result | keep
    return result
