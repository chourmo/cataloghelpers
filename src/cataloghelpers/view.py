"""A view: the part of a Data dataset to read or to export.

See ``Dataset.select()`` and ``Catalog.zone()``. Zones and geometries need
shapely and pyproj, imported only when used.
"""

import json
import warnings
from dataclasses import KW_ONLY, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pyarrow as pa
import pyarrow.dataset as pds
import pyarrow.parquet as pq

from .areas import LEVELS, area_columns, area_filter
from .names import Category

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
        level (str): Level of ``codes``: commune, department, epci or iris.
        codes (tuple): Codes of the area, to filter the tables without geometry.
        source (dict): Where the zone comes from, written in the exports.
    """

    geometry: Any
    crs: Any
    _: KW_ONLY
    level: str | None = None
    codes: tuple[str, ...] = ()
    source: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.geometry is None or self.geometry.is_empty:
            raise ValueError("The geometry of the zone is empty.")
        if (self.level is None) != (not self.codes):
            raise ValueError("Give both the level and the codes of the zone.")
        if self.level is not None and self.level not in LEVELS:
            raise ValueError(f"level must be one of {', '.join(LEVELS)}.")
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
        codes = f", {self.level}={list(self.codes)}" if self.codes else ""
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
            raise ValueError("A margin needs a projected CRS, not degrees.")
        return Zone(
            self.geometry.buffer(margin),
            self.crs,
            level=self.level,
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
            level=self.level,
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
        files (tuple): The Parquet files to read.
    """

    dataset: "Dataset"
    columns: tuple[str, ...]
    geometry: str | None
    edition: str | None
    where: dict
    zone: Zone | None
    clip: bool
    files: tuple[Path, ...]

    def __repr__(self) -> str:
        parts = [f"{len(self.columns)} columns"]
        parts += [f"{k}={v}" for k, v in self.where.items()]
        if self.zone is not None:
            parts.append(repr(self.zone))
        if self.clip:
            parts.append("clip")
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
        areas = area_columns(self.dataset.metadata())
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
        tuple(files),
    )
    if zone is not None and geometry is None:
        _code_filter(view, area_columns(dataset.metadata()), schemas[0].names)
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


def _code_filter(view: View, areas: dict[str, str], names):
    """The filter of a table without geometry."""
    zone = view.zone
    areas = {k: v for k, v in areas.items() if k in names}
    keep = area_filter(areas, zone.level, zone.codes) if zone.level else None
    if keep is None:
        raise ValueError(
            f"{view.dataset!r} has no geometry and cannot be limited to the zone: "
            "declare its area_columns in metadata.yaml and use a zone with codes, or "
            "select all its rows, without zone."
        )
    return keep


def _read_parquet(path: Path, view: View, areas: dict[str, str]) -> _Part:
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

    read = [c for c in view.columns if c in schema.names]
    geometry = [] if view.geometry is None else [view.geometry]
    # as a dataset of one file: Arrow filters while reading, without adding the
    # partition values
    table = pds.dataset(path, format="parquet").to_table(
        columns=[*read, *geometry], filter=keep
    )
    values, columns = _keys(view.dataset, path), []
    for name in view.columns:
        if name in read:
            columns.append(table[name])
        else:
            columns.append(pa.repeat(pa.scalar(values[name]), table.num_rows))
    # without the metadata of the file (pandas, geo), no longer true
    part = _Part(pa.table(columns, names=list(view.columns)))
    if view.geometry is None:
        return part
    part.geometry = _import("shapely").from_wkb(_numpy(table[view.geometry]))
    part.crs = crs
    return part if zone is None else _in_zone(part, zone)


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


def make_zone(dataset, column, value, *, level, margin, edition, where) -> Zone:
    """See ``Catalog.zone()``."""
    shapely = _import("shapely")
    view = select(
        dataset, [column], edition=edition, where=where, zone=None, clip=False
    )
    if view.geometry is None:
        raise ValueError(f"{dataset!r} has no geometry.")
    part = view._read()
    values = [value] if isinstance(value, (str, int)) else list(value)
    values = [str(v) for v in values]
    found = part.table[column].cast(pa.string()).to_pylist()
    missing = [v for v in values if v not in set(found)]
    if missing or not values:
        raise ValueError(
            f"{dataset!r}: no row where {column} is {', '.join(missing) or 'given'}."
        )
    geometry = shapely.union_all(
        shapely.make_valid(part.geometry[[v in values for v in found]])
    )
    level = level or area_columns(dataset.metadata()).get(column)
    source = {"dataset": dataset.ref, "column": column, "values": values}
    if view.edition is not None:
        source["edition"] = view.edition
    zone = Zone(
        geometry,
        part.crs,
        level=level,
        codes=tuple(values) if level else (),
        source=source,
    )
    return zone.buffer(margin) if margin else zone
