"""The documentation of the columns of a dataset.

A column is documented in the metadata of its Parquet field, written by the
producer (see provenancehelpers), or by hand in the ``columns`` key of
``metadata.yaml``; ``metadata.yaml`` wins, column by column.
"""

import yaml


def merge_columns(
    names: list[str], from_files: dict[str, dict], from_metadata: dict | None
) -> dict[str, dict]:
    """The documentation of the columns, by name.

    ``names`` are the columns of the files, in their order; the columns
    documented only in ``metadata.yaml`` come after them. A column of
    ``metadata.yaml`` replaces the whole documentation of the files.
    """
    documented = {**from_files, **(from_metadata or {})}
    order = list(names) + [n for n in documented if n not in names]
    return {n: dict(documented[n]) for n in order if n in documented}


def columns_template(columns: list[tuple[str, str]], documented: dict) -> str:
    """The ``columns`` key of a ``metadata.yaml``, to paste and fill in.

    ``columns`` are the ``(name, type)`` of the files. The documented columns
    keep their documentation; the others get an empty description, which
    ``metadata.yaml`` refuses until it is filled in. Each column is followed by
    its type, as a comment.
    """
    content = {
        name: dict(documented.get(name) or {"description": ""}) for name, _ in columns
    }
    text = yaml.safe_dump(
        {"columns": content}, allow_unicode=True, sort_keys=False, width=88
    )
    types = iter(type_ for _, type_ in columns)
    lines = []
    for line in text.splitlines():
        if line.startswith("  ") and not line.startswith("   "):
            line += f"  # {next(types)}"
        lines.append(line)
    return "\n".join(lines) + "\n"
