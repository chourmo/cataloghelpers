"""Export of views and tables to one GeoPackage, for QGIS.

See ``Catalog.export_geopackage()``. Needs pyogrio, shapely and pyproj (``pip``
extra: ``cataloghelpers[export]``), imported only when used. Everything goes
through Arrow tables, whose types and missing values are kept.
"""

import json
import sqlite3
import tempfile
import warnings
from collections import Counter
from contextlib import closing
from pathlib import Path

import provenancehelpers as ph
import pyarrow as pa

from .dataset import Dataset
from .names import NotFoundError
from .styles import missing_columns
from .view import View, Zone, _crs, _crs_name, _import, _Part, _reproject, with_geometry

GEOMETRY = "geom"
"""Name of the geometry column of the exported layers."""

_FAMILIES = ({1, 5}, {3, 6}, {0, 4})  # lines, polygons, points: single and multi


# --- content of the layers ----------------------------------------------------


def _read_table(name: str, source) -> tuple[_Part, dict | None]:
    """A table already in memory, and its provenance block, if any."""
    if isinstance(source, pa.Table):
        return _Part(source), ph.from_metadata(source.schema.metadata)
    if not (hasattr(source, "dtypes") and hasattr(source, "columns")):
        raise TypeError(
            f"Layer '{name}': give a view (dataset.select()), a GeoDataFrame, a "
            f"DataFrame or a pyarrow Table, not {type(source).__name__}."
        )
    block = source.attrs.get("provenance")
    if not hasattr(source, "active_geometry_name"):
        return _Part(_from_pandas(source)), block
    if source.active_geometry_name is None:
        raise ValueError(f"Layer '{name}' has no active geometry.")
    if source.crs is None:
        raise ValueError(f"Layer '{name}' has no CRS.")
    kept = [c for c, t in source.dtypes.items() if getattr(t, "name", "") != "geometry"]
    part = _Part(_from_pandas(source[kept]))
    part.geometry, part.crs = source.geometry.to_numpy(), _crs(source.crs)
    return part, block


def _from_pandas(df) -> pa.Table:
    import pandas as pd

    return pa.Table.from_pandas(pd.DataFrame(df), preserve_index=False)


def _json_text(value) -> str | None:
    if value is None:
        return None
    value = _without_binary(value)
    try:
        return json.dumps(value, ensure_ascii=False, default=str, allow_nan=False)
    except ValueError:  # NaN and infinity do not exist in JSON
        return json.dumps(_finite(value), ensure_ascii=False, default=str)


def _without_binary(value):
    """A nested value without its binary fields (geometries), which are not text."""
    if isinstance(value, dict):
        return {
            k: _without_binary(v) for k, v in value.items() if not isinstance(v, bytes)
        }
    if isinstance(value, list):
        return [_without_binary(v) for v in value if not isinstance(v, bytes)]
    return value


def _finite(value):
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    if isinstance(value, float) and value - value != 0:
        return None
    return value


def to_geopackage_types(table: pa.Table) -> tuple[pa.Table, list[str]]:
    """A table with types that a GeoPackage can store.

    Nested columns (struct, list, map) become JSON text, without their geometries;
    their names are returned.
    """
    nested, arrays, names = [], [], table.column_names
    for name, column in zip(names, table.columns, strict=True):
        if pa.types.is_dictionary(column.type):
            column = column.cast(column.type.value_type)
        kind = column.type
        if pa.types.is_nested(kind):
            nested.append(name)
            column = pa.array([_json_text(v) for v in column.to_pylist()], pa.string())
        elif pa.types.is_decimal(kind) or pa.types.is_float16(kind):
            column = column.cast(pa.float64())
        elif pa.types.is_uint64(kind):
            column = column.cast(pa.int64())
        elif pa.types.is_duration(kind):
            column = pa.array([_text(v) for v in column.to_pylist()], pa.string())
        elif (
            pa.types.is_null(kind) or pa.types.is_time(kind) or kind == pa.string_view()
        ):
            column = column.cast(pa.string())
        arrays.append(column)
    # without the metadata of the file (pandas, geo), no longer true
    return pa.table(arrays, names=names) if names else table, nested


def _text(value) -> str | None:
    return None if value is None else str(value)


def _check_names(name: str, columns: list[str]) -> None:
    counts = Counter(c.lower() for c in [*columns, GEOMETRY])
    same = [c for c, n in counts.items() if n > 1]
    if same:
        raise ValueError(
            f"Layer '{name}': several columns named {', '.join(same)} (a GeoPackage "
            f"ignores the case, and '{GEOMETRY}' is its geometry), select others."
        )


def _one_type(geometry):
    """The geometries and their GDAL type; single ones become multiple when the
    layer has both."""
    shapely = _import("shapely")
    ids = shapely.get_type_id(geometry)
    present = {int(i) for i in ids if i >= 0}
    for single, multi, make, family in zip(
        (1, 3, 0),
        (5, 6, 4),
        (shapely.multilinestrings, shapely.multipolygons, shapely.multipoints),
        _FAMILIES,
        strict=True,
    ):
        if present == family:
            geometry = geometry.copy()
            alone = ids == single
            geometry[alone] = make(geometry[alone][:, None])
            present = {multi}
    names = ("Point", "LineString", "LinearRing", "Polygon", "MultiPoint")
    names += ("MultiLineString", "MultiPolygon", "GeometryCollection")
    kind = names[present.pop()] if len(present) == 1 else "Unknown"
    if kind != "Unknown" and shapely.has_z(geometry).any():
        kind += " Z"
    return geometry, kind


# --- writing ------------------------------------------------------------------


def write_layer(path: Path, name: str, part: _Part, metadata: dict | None) -> None:
    """Adds a layer to a GeoPackage, created with the first one."""
    pyogrio = _import("pyogrio")
    table, options = part.table, {"append": path.exists()}
    if any(c.lower() == "fid" for c in table.column_names):
        options["FID"] = "gpkg_fid"  # the identifier of the rows, else "fid"
    if metadata is not None:
        options["dataset_metadata"] = metadata
    if part.geometry is not None:
        geometry, kind = _one_type(part.geometry)
        wkb = _import("shapely").to_wkb(geometry, flavor="iso")
        table = with_geometry(table, GEOMETRY, wkb, part.crs)
        options |= {"geometry_name": GEOMETRY, "geometry_type": kind}
        options["crs"] = part.crs.to_wkt()
    pyogrio.write_arrow(table, path, layer=name, driver="GPKG", **options)


STYLE_TABLE = """\
CREATE TABLE layer_styles (
    id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    f_table_catalog TEXT(256), f_table_schema TEXT(256), f_table_name TEXT(256),
    f_geometry_column TEXT(256), styleName TEXT(30), styleQML TEXT, styleSLD TEXT,
    useAsDefault BOOLEAN, description TEXT, owner TEXT(30), ui TEXT(30),
    update_time DATETIME DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
)"""
"""The table where QGIS looks for the styles of a GeoPackage."""


def write_styles(path: Path, styles: list[dict]) -> None:
    """Adds the styles to the ``layer_styles`` table read by QGIS."""
    if not styles:
        return
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(STYLE_TABLE)
        db.execute(
            "INSERT INTO gpkg_contents (table_name, data_type, identifier) "
            "VALUES ('layer_styles', 'attributes', 'layer_styles')"
        )
        db.executemany(
            "INSERT INTO layer_styles (f_table_catalog, f_table_schema, f_table_name, "
            "f_geometry_column, styleName, styleQML, styleSLD, useAsDefault, "
            "description, owner) VALUES ('', '', :layer, :geometry, :name, :qml, '', "
            ":default, :description, '')",
            styles,
        )


def _layer_styles(name: str, dataset: Dataset | None, part: _Part, style) -> list[dict]:
    """The styles of a layer: the one asked for, or the default one of the
    dataset, and the other ones of the dataset whose columns are exported."""
    if style is False or part.geometry is None:
        return []
    declared = {} if dataset is None else dataset.styles()
    chosen = style
    if chosen is None:
        chosen = next((k for k, v in declared.items() if v["default"]), None)
    elif isinstance(chosen, str) and chosen in declared:
        pass
    elif Path(chosen).suffix.lower() == ".qml":
        path = Path(chosen)
        chosen = path.stem
        declared = {**declared, chosen: {"path": path, "description": ""}}
    else:
        raise ValueError(
            f"Layer '{name}': no style '{chosen}', the dataset has: "
            f"{', '.join(declared) or 'none'}."
        )
    result = []
    for key, spec in declared.items():
        if not spec["path"].is_file():
            raise FileNotFoundError(f"Layer '{name}': no style file '{spec['path']}'.")
        missing = missing_columns(spec["path"], part.table.column_names)
        if missing and key != chosen:
            continue
        if missing:
            warnings.warn(
                f"Layer '{name}': the style '{key}' uses columns that are not "
                f"exported: {', '.join(missing)}.",
                stacklevel=4,
            )
        result.append(
            {
                "layer": name,
                "geometry": GEOMETRY,
                "name": key,
                "qml": spec["path"].read_text(encoding="utf-8"),
                "default": key == chosen,
                "description": spec["description"],
            }
        )
    return result


def _credits(dataset: Dataset) -> dict:
    """What a user of the export must know of a dataset."""
    data = dataset.metadata() or {}
    keys = ("title", "license", "providers", "via")
    return {"dataset": dataset.ref} | {k: data[k] for k in keys if k in data}


def _check_destination(path: Path) -> Path:
    if path.suffix.lower() != ".gpkg":
        raise ValueError(f"'{path.name}' must end with .gpkg.")
    if path.exists():
        raise FileExistsError(
            f"'{path}' already exists and may have been edited: give another name, or "
            "delete it first."
        )
    if not path.parent.is_dir():
        raise FileNotFoundError(f"No folder '{path.parent}'.")
    return path


def _datasets_of(catalog, sources: list[dict]) -> list[Dataset]:
    """The datasets of the catalog among the sources of a table."""
    result = {}
    for ref in dict.fromkeys(s["dataset"] for s in sources if "dataset" in s):
        try:
            dataset = catalog.dataset(ref)
        except (NotFoundError, ValueError):
            continue
        result[dataset.ref] = dataset
    return list(result.values())


def export_geopackage(catalog, path, layers, *, styles=None, crs=None) -> list[dict]:
    """See ``Catalog.export_geopackage()``."""
    for module in ("pyogrio", "shapely", "pyproj"):
        _import(module)
    path, styles = _check_destination(Path(path)), dict(styles or {})
    if not isinstance(layers, dict) or not layers:
        raise ValueError("layers must map names to views or tables.")
    twice = [n for n, k in Counter(n.lower() for n in layers).items() if k > 1]
    if twice:
        raise ValueError(f"Several layers named {', '.join(twice)}, without case.")
    if unknown := set(styles) - set(layers):
        raise ValueError(f"styles: no layer {', '.join(sorted(unknown))}.")
    if any(s is True for s in styles.values()):
        raise ValueError("A style is a name, a path or False.")
    crs = None if crs is None else _crs(crs)

    contents, sources, written, rows = [], [], [], []
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".export-") as folder:
        temporary = Path(folder) / path.name
        for name, source in layers.items():
            content = {"layer": name}
            if isinstance(source, View):
                part, dataset = source._read(), source.dataset
                used = [dataset]
                sources += [
                    ph.source(f, edition=source.edition, dataset=dataset.ref)
                    for f in source.files
                ]
                content |= {"where": source.where, "zone": _describe(source.zone)}
                content |= {"clip": source.clip, "explode": source.explode}
            else:
                part, block = _read_table(name, source)
                dataset, known = None, []
                if block is not None and not ph.validate(block):
                    known = block.get("sources", [])
                sources += known
                used = _datasets_of(catalog, known)
            if part.geometry is not None:
                crs = part.crs if crs is None else crs
                part.geometry = _reproject(part.geometry, part.crs, crs)
                part.crs = crs
            part.table, nested = to_geopackage_types(part.table)
            _check_names(name, part.table.column_names)
            layer_styles = _layer_styles(name, dataset, part, styles.get(name))
            written += layer_styles
            credit = [_credits(d) for d in used]
            contents.append(
                content | {"columns": part.table.column_names, "datasets": credit}
            )
            licenses = dict.fromkeys(c.get("license", "unknown") for c in credit)
            rows.append(
                {
                    "layer": name,
                    "dataset": ", ".join(d.ref for d in used) or None,
                    "edition": source.edition if isinstance(source, View) else None,
                    "rows": len(part),
                    "columns": part.table.num_columns,
                    "json_columns": nested,
                    "styles": [s["name"] for s in layer_styles],
                    "license": ", ".join(licenses) or "unknown",
                }
            )
            metadata = None
            if len(rows) == len(layers):  # everything is known with the last one
                metadata = {"provenance": _provenance(sources, contents)}
            write_layer(temporary, name, part, metadata)
        write_styles(temporary, written)
        _check_destination(path)
        temporary.rename(path)
    return rows


def _provenance(sources: list[dict], contents: list[dict]) -> str:
    """The provenance block of an export (see provenancehelpers), as JSON."""
    unique = {json.dumps(s, sort_keys=True): s for s in sources}
    block = ph.make_provenance(
        "cataloghelpers",
        software=["pyogrio", "shapely"],
        sources=unique.values(),
        parameters={"layers": contents},
    )
    return json.dumps(block, ensure_ascii=False)


def _describe(zone: Zone | None) -> dict | None:
    if zone is None:
        return None
    result = {"crs": _crs_name(zone.crs), "bounds": list(zone.geometry.bounds)}
    if zone.codes and "values" not in zone.source:
        result["codes"] = {k: list(v) for k, v in zone.codes.items()}
    return result | zone.source
