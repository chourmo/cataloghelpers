"""QGIS styles of a dataset: ``.qml`` files in its ``_styles`` folder.

The ``styles`` key of ``metadata.yaml`` declares them, by name:

    styles:
      width: {file: width.qml, default: true, description: Width of the street}

The folder starts with ``_``: it is ignored when the data are read.
"""

import re
import xml.etree.ElementTree as ET
from pathlib import Path, PurePath

STYLES_FOLDER = "_styles"

_PLAIN = re.compile(r"\w+")
_TEXT = re.compile(r"'(?:[^']|'')*'")
_QUOTED = re.compile(r'"((?:[^"]|"")+)"')


def validate_styles(value) -> list[str]:
    """Returns the problems of a ``styles`` metadata value."""
    message = (
        "'styles' must map names to {file: name.qml, default: true, description: text}"
    )
    if not isinstance(value, dict) or not value:
        return [message]
    problems = []
    for name, spec in value.items():
        if (
            not isinstance(name, str)
            or not isinstance(spec, dict)
            or not set(spec) <= {"file", "default", "description"}
            or not isinstance(spec.get("default", False), bool)
            or not isinstance(spec.get("description", ""), str)
        ):
            problems.append(f"{message} ('{name}')")
            continue
        file = spec.get("file")
        if (
            not isinstance(file, str)
            or not file.lower().endswith(".qml")
            or PurePath(file).name != file
            or "\\" in file
        ):
            problems.append(
                f"'styles' '{name}': file must be the name of a .qml file of "
                f"{STYLES_FOLDER}"
            )
    if (
        sum(isinstance(s, dict) and s.get("default") is True for s in value.values())
        > 1
    ):
        problems.append("'styles': only one style can be the default one")
    return problems


def style_columns(path: Path) -> set[str]:
    """The columns that the symbols and labels of a QML style depend on.

    Reads the attribute of categories and graduations, the rules, the labels
    and the data-defined properties. Not the list of fields that QGIS saves in
    each style, whose columns may be missing without harm.

    Raises:
        ValueError: If the file is not XML.
    """
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        raise ValueError(f"'{path.name}' is not a QML style: {e}") from None
    columns = set()

    def expression(text: str | None) -> None:
        for name in _QUOTED.findall(_TEXT.sub("", text or "")):
            columns.add(name.replace('""', '"'))

    def attribute(text: str | None) -> None:
        if text and _PLAIN.fullmatch(text):
            columns.add(text)
        else:
            expression(text)

    for section in ("renderer-v2", "labeling"):
        for top in root.iter(section):
            for element in top.iter():
                if element.tag == "renderer-v2":
                    attribute(element.get("attr"))
                elif element.tag == "rule":
                    expression(element.get("filter"))
                elif element.tag == "text-style":
                    name = element.get("fieldName")
                    if element.get("isExpression") == "1":
                        expression(name)
                    elif name:
                        columns.add(name)
                elif element.tag == "Option" and element.get("type") == "QString":
                    if element.get("name") == "expression":
                        expression(element.get("value"))
                    elif element.get("name") == "field":
                        attribute(element.get("value"))
    return columns


def missing_columns(path: Path, names) -> list[str]:
    """The columns of a style absent from ``names`` (compared without case, as
    QGIS does); ``fid``, the identifier of a GeoPackage, is always there."""
    known = {n.lower() for n in names} | {"fid"}
    return sorted(c for c in style_columns(path) if c.lower() not in known)
