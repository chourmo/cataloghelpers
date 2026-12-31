"""A view: the part of a Data dataset to read or to export.

See ``Dataset.select()`` and ``Catalog.zone()``. Zones and geometries need
shapely and pyproj, imported only when used.
"""

import json
import warnings
from dataclasses import KW_ONLY, dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as pds
import pyarrow.parquet as pq

from .areas import LEVELS, area_columns, area_filter
from .names import Category
from .references import ARRONDISSEMENTS

if TYPE_CHECKING:
    from .dataset import Dataset


def _import(name: str):
    import importlib

    try:
        return importlib.import_module(name)
    except ImportError as e:
        raise ImportError(
            f"This needs pyogrio, shapely and pyproj ({e}): install them, or "
            "cataloghelpers[export] with pip."
        ) from e


def _crs(value):
    return _import("pyproj").CRS.from_user_input(value)


def _crs_name(crs) -> str:
    authority = crs.to_authority()
    return ":".join(authority) if authority else crs.name


def _reproject(geometry, source, target):
    """Geometries in another CRS; heights are unchanged."""
    if source == target:
        return geometry
    shapely = _import("shapely")
    convert = _import("pyproj").Transformer.from_crs(source, target, always_xy=True)
    return shapely.transform(geometry, convert.transform, interleaved=False)


@dataclass(frozen=True, eq=False)
class Zone:
    """The area of a view: a geometry, and the codes it stands for, if any.

    ``Catalog.zone()`` makes one from an entity of a dataset (a commune).

    Attributes:
        geometry: A shapely geometry.
        crs: Its CRS: anything pyproj reads, as ``2154`` or ``"EPSG:2154"``.
        codes (dict): Codes of the area by level (commune, department, region,
            epci or iris), to filter the tables without geometry. Each level must
            stand for the whole area: ``{"commune": ["13055"]}``.
        source (dict): Where the zone comes from, written in the exports.
    """

    geometry: Any
    crs: Any
    _: KW_ONLY
    codes: dict[str, tuple[str, ...]] = field(default_factory=dict)
    source: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.geometry is None or self.geometry.is_empty:
            raise ValueError("The geometry of the zone is empty.")
        if not isinstance(self.codes, dict) or not set(self.codes) <= set(LEVELS):
            raise ValueError(f"codes must map levels to codes: {', '.join(LEVELS)}.")
        if any(isinstance(c, str) or not c for c in self.codes.values()):
            raise ValueError("codes must give a list of codes for each level.")
        codes = {k: tuple(str(c) for c in v) for k, v in self.codes.items()}
        object.__setattr__(self, "codes", codes)
        object.__setattr__(self, "crs", _crs(self.crs))

    @classmethod
    def from_bounds(cls, xmin, ymin, xmax, ymax, crs) -> "Zone":
        """A rectangle."""
        shapely = _import("shapely")
        if xmin >= xmax or ymin >= ymax:
            raise ValueError("The bounds must be xmin, ymin, xmax, ymax.")
        return cls(shapely.box(xmin, ymin, xmax, ymax), crs)

    def __repr__(self) -> str:
        bounds = ", ".join(f"{b:g}" for b in self.geometry.bounds)
        codes = "".join(
            f", {k}={list(v) if len(v) < 4 else f'{len(v)} codes'}"
            for k, v in self.codes.items()
        )
        return (
            f"Zone({self.geometry.geom_type} [{bounds}], {_crs_name(self.crs)}{codes})"
        )

    def buffer(self, margin: float) -> "Zone":
        """The zone with a margin, in the unit of its CRS (meters).

        The codes are kept: a table without geometry has no margin.

        Raises:
            ValueError: If the CRS is geographic (degrees).
        """
        if self.crs.is_geographic:
            raise ValueError("A margin needs a projected CRS, not degrees: give crs.")
        return Zone(
            self.geometry.buffer(margin),
            self.crs,
            codes=self.codes,
            source={**self.source, "margin": margin},
        )

    def to_crs(self, crs) -> "Zone":
        """The zone in another CRS; its long edges are cut to follow the map."""
        shapely = _import("shapely")
        crs = _crs(crs)
        if crs == self.crs:
            return self
        xmin, ymin, xmax, ymax = self.geometry.bounds
        step = max(xmax - xmin, ymax - ymin) / 100
        geometry = shapely.segmentize(self.geometry, step) if step else self.geometry
        return Zone(
            _reproject([geometry], self.crs, crs)[0],
            crs,
            codes=self.codes,
            source=self.source,
        )


@dataclass
class _Part:
    """Rows of a file: attributes, geometries (None for a plain table), CRS."""

    table: pa.Table
    geometry: Any = None
    crs: Any = None

    def __len__(self) -> int:
        # Arrow forgets the number of rows of a table without column
        return self.table.num_rows if self.geometry is None else len(self.geometry)

    def filter(self, keep) -> "_Part":
        """The rows, with a geometry, where ``keep`` is True."""
        table = self.table
        if table.num_columns:
            table = table.filter(pa.array(keep))
        return _Part(table, self.geometry[keep], self.crs)


@dataclass(frozen=True, eq=False)
class View:
    """The part of a Data dataset to read or to export: columns, partitions, zone.

    Made by ``Dataset.select()``. Only the schemas are read until ``read()`` or
    ``Catalog.export_geopackage()``.

    Attributes:
        dataset (Dataset): The dataset, with its license and styles.
        columns (tuple): The columns, in order, without the geometry.
        geometry (str): Name of the geometry column, None if there is none.
        edition (str): The edition read, for a dataset partitioned by
            ``edition``.
        where (dict): The partition values, with that of ``edition``.
        zone (Zone): The area, None for all of it.
        clip (bool): True if the geometries are cut at the edge of the zone.
        explode (str): The nested column with one row per element, or None.
        files (tuple): The Parquet files to read.
    """

    dataset: "Dataset"
    columns: tuple[str, ...]
    geometry: str | None
    edition: str | None
    where: dict
    zone: Zone | None
    clip: bool
    explode: str | None
    files: tuple[Path, ...]

    def __repr__(self) -> str:
        parts = [f"{len(self.columns)} columns"]
        parts += [f"{k}={v}" for k, v in self.where.items()]
        if self.zone is not None:
            parts.append(repr(self.zone))
        if self.clip:
            parts.append("clip")
        if self.explode is not None:
            parts.append(f"explode={self.explode}")
        return f"View({self.dataset.ref}, {', '.join(parts)})"

    def read(self) -> pa.Table:
        """The rows of the view, as a pyarrow Table.

        The geometry is the last column, in WKB with its CRS:
        ``geopandas.GeoDataFrame.from_arrow(view.read())``.
        """
        part = self._read()
        if part.geometry is None:
            return part.table
        wkb = _import("shapely").to_wkb(part.geometry, flavor="iso")
        return with_geometry(part.table, self.geometry, wkb, part.crs)

    def _read(self) -> _Part:
        """The attributes and geometries of the view.

        The only place where the data of a dataset are read: its access rights
        will be checked here (not done yet).
        """
        areas = area_columns(self.dataset.columns())
        parts = [_read_parquet(f, self, areas) for f in self.files]
        table = pa.concat_tables([p.table for p in parts])
        if self.geometry is None:
            return _Part(table)
        import numpy as np

        crs = parts[0].crs
        geometry = [_reproject(p.geometry, p.crs, crs) for p in parts]
        part = _Part(table, np.concatenate(geometry), crs)
        return _clip(part, self.zone) if self.clip else part


def with_geometry(table: pa.Table, name: str, wkb, crs) -> pa.Table:
    """A table with a last column of geometries, described as GeoArrow WKB."""
    description = {
        "ARROW:extension:name": "geoarrow.wkb",
        "ARROW:extension:metadata": json.dumps({"crs": crs.to_json_dict()}),
    }
    column = pa.field(name, pa.binary(), metadata=description)
    return pa.table(
        [*table.columns, pa.array(wkb, pa.binary())],
        schema=pa.schema([*table.schema, column]),
    )


def select(
    dataset: "Dataset",
    columns: list[str] | None,
    *,
    edition: str | None,
    where: dict | None,
    zone: Zone | None,
    clip: bool,
    explode: str | None = None,
) -> View:
    """See ``Dataset.select()``."""
    if dataset.category is not Category.DATA:
        raise ValueError(
            f"{dataset!r}: only Data datasets are selected, convert the source first."
        )
    if isinstance(columns, str):
        raise ValueError("columns must be a list of names.")
    where = {k: str(v) for k, v in (where or {}).items() if v is not None}
    if edition is not None:
        if where.get("edition", str(edition)) != str(edition):
            raise ValueError("edition and where give two different editions.")
        where["edition"] = str(edition)
    elif "edition" in dataset.partition_keys() and "edition" not in where:
        # editions repeat the same objects: never mixed
        partitions = [
            p["edition"]
            for p in dataset.partitions()
            if all(p.get(k) == v for k, v in where.items())
        ]
        if partitions:
            where["edition"] = max(partitions)
    files = [f for f in dataset.files(where=where) if f.suffix.lower() == ".parquet"]
    if not files:
        given = f" where {where}" if where else ""
        raise ValueError(f"{dataset!r}: no Parquet file{given}.")

    schemas = [pq.read_schema(f) for f in files]
    first = [(f.name, f.type) for f in schemas[0]]
    different = [
        f.relative_to(dataset.path).as_posix() if f != dataset.path else f.name
        for f, s in zip(files, schemas, strict=True)
        if [(x.name, x.type) for x in s] != first
    ]
    if different:
        raise ValueError(
            f"{dataset!r}: the columns of {', '.join(different)} are not those of "
            f"{files[0].name}; use where, or make several datasets."
        )

    geometry, hidden = _geometry_columns(schemas[0], files[0].name)
    keys = [k for k in _keys(dataset, files[0]) if k not in schemas[0].names]
    names = [n for n in [*schemas[0].names, *keys] if n not in hidden]
    names = [n for n in names if n != geometry]
    if explode is not None:
        names = _exploded_names(schemas[0], names, explode, geometry)
    chosen = names if columns is None else [c for c in columns if c != geometry]
    unknown = [c for c in chosen if c not in names]
    if unknown:
        raise ValueError(f"{dataset!r}: no column {', '.join(unknown)}.")
    if clip and (zone is None or geometry is None):
        raise ValueError("clip needs a zone and a dataset with a geometry.")
    view = View(
        dataset,
        tuple(chosen),
        geometry,
        where.get("edition"),
        where,
        zone,
        clip,
        explode,
        tuple(files),
    )
    if zone is not None and geometry is None:
        areas = area_columns(dataset.columns())
        _code_filter(view, areas, schemas[0].names, warn=True)
    return view


# --- reading ------------------------------------------------------------------


def _keys(dataset: "Dataset", path: Path) -> dict[str, str]:
    from .dataset import _partition_values

    return _partition_values(path.relative_to(dataset.path))


def _geo(schema: pa.Schema) -> dict:
    return json.loads((schema.metadata or {}).get(b"geo", b"{}"))


def _geometry_columns(schema: pa.Schema, name: str) -> tuple[str | None, set[str]]:
    """The main geometry, and the columns left out: the other geometries and the
    bounding boxes of GeoParquet."""
    geo = _geo(schema)
    infos, primary = geo.get("columns", {}), geo.get("primary_column")
    if primary is None:
        return None, set()
    others = [n for n in infos if n != primary]
    if others:
        warnings.warn(
            f"{name}: only the geometry '{primary}' is read, not {', '.join(others)}.",
            stacklevel=4,
        )
    if infos[primary].get("encoding") != "WKB":
        raise ValueError(f"{name}: only WKB geometries are read.")
    if infos[primary].get("crs", "") is None:
        raise ValueError(f"{name}: the geometry has no CRS.")
    boxes = {
        i["covering"]["bbox"]["xmin"][0]
        for i in infos.values()
        if "bbox" in i.get("covering", {})
    }
    return primary, boxes | set(others)


def _code_filter(view: View, areas, names, *, warn: bool = False):
    """The filter of a table without geometry."""
    zone = view.zone
    areas = {k: v for k, v in areas.items() if k in names}
    year = str(zone.source.get("edition", ""))[:4]
    year = int(year) if year.isdigit() else None
    keep = area_filter(areas, zone.codes, year, warn=warn)
    if keep is None:
        raise ValueError(
            f"{view.dataset!r} has no geometry and cannot be limited to the zone: "
            "declare the reference of its columns of area codes (columns key of "
            "metadata.yaml) and use a zone with codes, or select all its rows, "
            "without zone."
        )
    return keep


def _read_parquet(path: Path, view: View, areas: dict[str, dict]) -> _Part:
    """The rows of a file; its bounding boxes, if any, avoid reading the others."""
    schema, zone = pq.read_schema(path), view.zone
    keep, crs = None, None
    if view.geometry is not None:
        info = _geo(schema)["columns"][view.geometry]
        crs = _crs(info.get("crs", "OGC:CRS84"))
        if zone is not None:
            zone = zone.to_crs(crs)
            if bbox := info.get("covering", {}).get("bbox"):
                xmin, ymin, xmax, ymax = zone.geometry.bounds
                keep = (
                    (pds.field(*bbox["xmin"]) <= xmax)
                    & (pds.field(*bbox["xmax"]) >= xmin)
                    & (pds.field(*bbox["ymin"]) <= ymax)
                    & (pds.field(*bbox["ymax"]) >= ymin)
                )
    elif zone is not None:
        keep = _code_filter(view, areas, schema.names)

    values = _keys(view.dataset, path)
    if view.explode is None:
        wanted = list(view.columns)
    else:  # the parents of the elements, and the nested column
        fields = _element_fields(schema, view.explode)
        origins = {c.removeprefix(PARENT) for c in view.columns} | set(view.columns)
        wanted = [n for n in [*schema.names, *values] if n in origins]
        wanted = [n for n in dict.fromkeys(wanted) if n != view.explode]
        wanted.append(view.explode)
    read = [c for c in wanted if c in schema.names and c != view.geometry]
    geometry = [] if view.geometry is None else [view.geometry]
    # as a dataset of one file: Arrow filters while reading, without adding the
    # partition values
    table = pds.dataset(path, format="parquet").to_table(
        columns=[*read, *geometry], filter=keep
    )
    for name in wanted:
        if name not in schema.names:
            constant = pa.repeat(pa.scalar(values[name]), table.num_rows)
            table = table.append_column(name, constant)
    if view.explode is not None:
        table = _explode(table, view.explode, fields)
    # without the metadata of the file (pandas, geo), no longer true
    part = _Part(pa.table([table[c] for c in view.columns], names=list(view.columns)))
    if view.geometry is None:
        return part
    part.geometry = _import("shapely").from_wkb(_numpy(table[view.geometry]))
    part.crs = crs
    return part if zone is None else _in_zone(part, zone)


# --- nested columns -----------------------------------------------------------

PARENT = "parent_"
"""Prefix of the columns of a row hidden by those of its elements."""


def _element_fields(schema: pa.Schema, name: str) -> list[str]:
    """The fields of the elements of a list of structs."""
    kind = schema.field(name).type if name in schema.names else None
    if kind is None or not (
        (pa.types.is_list(kind) or pa.types.is_large_list(kind))
        and pa.types.is_struct(kind.value_type)
    ):
        raise ValueError(f"explode: '{name}' is not a column of lists of structs.")
    return [f.name for f in kind.value_type]


def _exploded_names(schema, names: list[str], name: str, geometry) -> list[str]:
    """The columns once a nested column is exploded."""
    fields = [f for f in _element_fields(schema, name) if f != geometry]
    result = [n for n in names if n != name]
    result += [f for f in fields if f not in names]
    return result + [PARENT + f for f in fields if f in names]


def _explode(table: pa.Table, name: str, fields: list[str]) -> pa.Table:
    """One row per element of a nested column; a row without element is kept.

    The fields of the elements replace the columns of the same name, kept with the
    prefix ``parent_``.
    """
    import numpy as np

    nested = table[name].combine_chunks()
    if isinstance(nested, pa.ChunkedArray):
        nested = nested.chunk(0) if nested.num_chunks else pa.array([], nested.type)
    counts = pc.fill_null(pc.list_value_length(nested), 0).to_numpy(
        zero_copy_only=False
    )
    rows = np.repeat(np.arange(len(counts)), np.maximum(counts, 1))
    has_element = np.repeat(counts > 0, np.maximum(counts, 1))
    # position of the element of each row, null for the rows kept as they are
    position = np.cumsum(has_element) - 1
    position = pa.array(position, pa.int64(), mask=~has_element)
    elements = pc.list_flatten(nested)
    parents = table.drop_columns([name]).take(pa.array(rows))
    columns = {c: parents[c] for c in parents.column_names}
    for field_name in fields:
        value = pc.struct_field(elements, field_name).take(position)
        if field_name in columns:
            before = columns[field_name]
            columns[PARENT + field_name] = before
            # the row itself when it has no element
            value = pc.if_else(pa.array(has_element), value.cast(before.type), before)
        columns[field_name] = value
    return pa.table(columns)


def _numpy(column):
    if isinstance(column.type, pa.ExtensionType):
        column = pa.chunked_array([c.storage for c in column.chunks], pa.binary())
    return column.to_numpy()


def _in_zone(part: _Part, zone: Zone) -> _Part:
    """The rows whose geometry touches the zone, given in the CRS of the rows."""
    shapely = _import("shapely")
    shapely.prepare(zone.geometry)
    keep = shapely.intersects(part.geometry, zone.geometry)
    return part.filter(keep)


def _clip(part: _Part, zone: Zone) -> _Part:
    """Geometries cut by the zone; what is left keeps the dimension it had."""
    shapely = _import("shapely")
    geometry, crs = part.geometry.copy(), part.crs
    dimensions = shapely.get_dimensions(geometry)
    invalid = ~shapely.is_valid(geometry)
    geometry[invalid] = shapely.make_valid(geometry[invalid])
    geometry = shapely.intersection(geometry, zone.to_crs(crs).geometry)
    for i in (shapely.get_type_id(geometry) == 7).nonzero()[0]:
        pieces = shapely.get_parts(geometry[i])
        same = shapely.get_dimensions(pieces) == dimensions[i]
        geometry[i] = shapely.union_all(pieces[same])
    keep = ~shapely.is_empty(geometry) & (
        shapely.get_dimensions(geometry) == dimensions
    )
    return _Part(part.table, geometry, crs).filter(keep)


# --- zone ---------------------------------------------------------------------


def make_zone(
    dataset,
    column,
    value,
    *,
    level=None,
    margin=0,
    crs=None,
    edition=None,
    where=None,
    explode=None,
) -> Zone:
    """See ``Catalog.zone()``."""
    shapely = _import("shapely")
    view = select(
        dataset,
        None,
        edition=edition,
        where=where,
        zone=None,
        clip=False,
        explode=explode,
    )
    if view.geometry is None:
        raise ValueError(f"{dataset!r} has no geometry.")
    if level is not None and level not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}.")
    areas = {k: v["level"] for k, v in area_columns(dataset.columns()).items()}
    areas = {k: v for k, v in areas.items() if k in view.columns}
    if level is not None:
        areas[column] = level
    values = [value] if isinstance(value, (str, int)) else list(value)
    values = [str(v) for v in values]

    # the column first: an unknown one is refused before reading
    names = tuple(dict.fromkeys([column, *areas]))
    if column not in view.columns:
        raise ValueError(f"{dataset!r}: no column {column}.")
    part = replace(view, columns=names)._read()
    column_values = part.table[column].cast(pa.string())
    found = pc.is_in(column_values, pa.array(values, pa.string()))
    missing = sorted(set(values) - set(column_values.filter(found).to_pylist()))
    if missing or not values:
        hint = ""
        children = {c for codes in ARRONDISSEMENTS.values() for c in codes}
        if explode is None and missing and set(missing) <= children:
            hint = " Municipal arrondissements may be nested: see explode."
        raise ValueError(
            f"{dataset!r}: no row where {column} is {', '.join(missing) or 'given'}."
            + hint
        )
    source = {"dataset": dataset.ref, "column": column, "values": values}
    if view.edition is not None:
        source["edition"] = view.edition
    zone = Zone(
        shapely.union_all(shapely.make_valid(part.geometry[found.to_numpy()])),
        part.crs,
        codes=_exact_codes(part.table, areas, found),
        source=source,
    )
    if crs is not None:
        zone = zone.to_crs(crs)
    return zone.buffer(margin) if margin else zone


def _exact_codes(table: pa.Table, areas: dict[str, str], found) -> dict[str, tuple]:
    """The codes that stand for the rows found and no other one, by level.

    An EPCI gives its communes, but not its department, which has other communes.
    """
    result = {}
    for name, level in areas.items():
        codes = table[name].cast(pa.string())
        inside = codes.filter(found)
        if inside.null_count:
            continue
        inside = pc.unique(inside)
        if pc.sum(pc.is_in(codes, inside)).as_py() == pc.sum(found).as_py():
            result[level] = tuple(sorted(inside.to_pylist()))
    return result
