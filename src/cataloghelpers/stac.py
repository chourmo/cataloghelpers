"""STAC 1.1 files generated from the catalog: ``catalog.json`` at the root and
in each theme, ``collection.json`` in each dataset folder with a
``metadata.yaml``. Links are relative (a self-contained catalog, which can be
moved or copied as it is).

Spatial extents come from the GeoParquet metadata of the files; they are
converted to WGS 84 with pyproj when it is installed (an optional dependency),
otherwise the whole world is given.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

import provenancehelpers as ph
import pyarrow.parquet as pq

from .columns import merge_columns
from .dataset import Dataset
from .metadata import parse_reference, to_datetime
from .names import CATALOG_FILES
from .partitioning import partitioning

STAC_VERSION = "1.1.0"
FILE_EXTENSION = "https://stac-extensions.github.io/file/v2.1.0/schema.json"
TABLE_EXTENSION = "https://stac-extensions.github.io/table/v1.2.0/schema.json"
PROCESSING_EXTENSION = "https://stac-extensions.github.io/processing/v1.2.0/schema.json"
MAX_ASSETS = 100
"""Above this number of files, the assets of a collection are not listed."""

WORLD = [-180.0, -90.0, 180.0, 90.0]
WGS84_CRS = ("OGC:CRS84", "EPSG:4326")

MEDIA_TYPES = {
    ".parquet": "application/vnd.apache.parquet",
    ".tif": "image/tiff; application=geotiff",
    ".tiff": "image/tiff; application=geotiff",
    ".gpkg": "application/geopackage+sqlite3",
    ".csv": "text/csv",
    ".zip": "application/zip",
    ".pdf": "application/pdf",
    ".json": "application/json",
    ".geojson": "application/geo+json",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


@dataclass(frozen=True)
class ParquetInfo:
    """What the footer of a Parquet file says."""

    columns: list[tuple[str, str]]
    row_count: int
    bbox: list[float] | None
    crs: object
    """PROJJSON dict, ``"OGC:CRS84"`` when GeoParquet gives no CRS, or None."""
    provenance: dict | None = None
    """The provenance block (see provenancehelpers), as stored."""
    geoparquet_version: str | None = None
    documented: dict = field(default_factory=dict)
    """The documentation of the columns in the field metadata, by name."""


def parquet_info(path: Path) -> ParquetInfo:
    """Reads the schema, the row count and the GeoParquet bbox of a file."""
    metadata = pq.read_metadata(path)
    schema = metadata.schema.to_arrow_schema()
    columns = [(f.name, str(f.type)) for f in schema]
    bbox, crs, version = None, None, None
    geo = (schema.metadata or {}).get(b"geo")
    if geo:
        geo = json.loads(geo)
        column = geo.get("columns", {}).get(geo.get("primary_column"), {})
        bbox = column.get("bbox")
        crs = column.get("crs", "OGC:CRS84")
        version = geo.get("version")
    return ParquetInfo(
        columns,
        metadata.num_rows,
        bbox,
        crs,
        ph.from_metadata(schema.metadata),
        version,
        ph.columns_from_schema(schema),
    )


def latest_provenance(infos) -> dict | None:
    """The most recent valid provenance block of files, None if there is none."""
    blocks = [
        i.provenance
        for i in infos
        if i.provenance is not None and not ph.validate(i.provenance)
    ]
    return max(blocks, key=lambda b: to_datetime(b["created"])) if blocks else None


def lineage(provenance: dict) -> str:
    """A one-line description of a provenance block."""
    producer = provenance["producer"]
    text = producer["name"]
    if producer.get("version"):
        text += f" {producer['version']}"
    if producer.get("format_version"):
        text += f" (format {producer['format_version']})"
    steps = [s["name"] for s in provenance.get("steps", [])]
    if steps:
        text += f"; steps: {', '.join(steps)}"
    sources = [
        s["file"] + (f" ({s['edition']})" if s.get("edition") else "")
        for s in provenance.get("sources", [])
    ]
    if sources:
        text += f"; sources: {', '.join(sources)}"
    return text


def _is_wgs84(crs) -> bool:
    if isinstance(crs, str):
        return crs in WGS84_CRS
    if isinstance(crs, dict):
        crs_id = crs.get("id", {})
        return f"{crs_id.get('authority')}:{crs_id.get('code')}" in (
            "OGC:CRS84",
            "EPSG:4326",
        )
    return False


def to_wgs84(bbox: list[float], crs) -> list[float] | None:
    """A bbox in WGS 84 (lon/lat), or None if it cannot be converted."""
    if len(bbox) != 4 or crs is None:
        return None
    if _is_wgs84(crs):
        return [float(v) for v in bbox]
    try:
        from pyproj import CRS, Transformer
    except ImportError:
        return None
    source = CRS.from_json_dict(crs) if isinstance(crs, dict) else CRS(crs)
    transformer = Transformer.from_crs(source, "OGC:CRS84", always_xy=True)
    return [float(v) for v in transformer.transform_bounds(*bbox)]


def _union(boxes: list[list[float]]) -> list[float]:
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def _href(*parts: str) -> str:
    """A relative href from path parts.

    Names are kept as they are, spaces and accents included: pystac does not
    decode percent-encoded local paths.
    """
    return "/".join(parts)


def _edition_date(edition: str) -> str:
    """The first day of an edition: ``2026`` → 2026-01-01."""
    year, month, day = (edition.split("-") + ["01", "01"])[:3]
    return to_datetime(f"{year}-{month}-{day}")


def collection(dataset: Dataset) -> dict:
    """The STAC collection of a dataset folder with a ``metadata.yaml``.

    Raises:
        FileNotFoundError: If the dataset has no ``metadata.yaml``.
        MetadataError: If it is invalid.
    """
    meta = dataset.metadata()
    if meta is None:
        raise FileNotFoundError(f"{dataset!r} has no metadata.yaml.")

    files = dataset.files()
    documentation = set(meta.get("documentation") or [])
    infos = {f: parquet_info(f) for f in files if f.suffix.lower() == ".parquet"}

    # spatial extent
    boxes = [
        b
        for info in infos.values()
        if info.bbox is not None and (b := to_wgs84(info.bbox, info.crs)) is not None
    ]
    bbox = _union(boxes) if boxes else WORLD

    # temporal extent
    editions = dataset.editions()
    if meta.get("temporal"):
        interval = [to_datetime(v) for v in meta["temporal"]]
    elif editions:
        interval = [_edition_date(editions[0]), _edition_date(editions[-1])]
    else:
        interval = [None, None]

    links = [
        {"rel": "root", "href": "../../../catalog.json", "type": "application/json"},
        {"rel": "parent", "href": "../../catalog.json", "type": "application/json"},
    ]
    if meta.get("via"):
        links.append({"rel": "via", "href": meta["via"]})
    provenance = latest_provenance(infos.values())
    references = list(meta.get("derived_from") or [])
    for block in (i.provenance for i in infos.values()):
        if block is None or ph.validate(block):
            continue
        for src in block.get("sources", []):
            if src.get("dataset") and src["dataset"] not in references:
                references.append(src["dataset"])
    for ref in references:
        try:
            theme, category, name = parse_reference(ref)
        except ValueError:
            continue  # a source dataset not written as theme/category/dataset
        links.append(
            {
                "rel": "derived_from",
                "href": "../../../"
                + _href(theme, category.value, name)
                + "/collection.json",
                "type": "application/json",
            }
        )
    if dataset.path.joinpath("README.md").is_file():
        links.append(
            {"rel": "describedby", "href": "./README.md", "type": "text/markdown"}
        )

    result = {
        "type": "Collection",
        "stac_version": STAC_VERSION,
        "stac_extensions": [FILE_EXTENSION, TABLE_EXTENSION],
        # unique in its parent, the theme catalog
        "id": f"{dataset.category.value.lower()}-{dataset.name}",
        "title": meta["title"],
        "description": meta["description"].strip(),
        "license": meta["license"],
        "extent": {
            "spatial": {"bbox": [bbox]},
            "temporal": {"interval": [interval]},
        },
        "links": links,
    }
    for key in ("providers", "keywords"):
        if meta.get(key):
            result[key] = (
                [dict(v) for v in meta[key]] if key == "providers" else meta[key]
            )

    if provenance is not None:
        # processing fields of a Collection go in a provider (or the assets)
        result["stac_extensions"].append(PROCESSING_EXTENSION)
        software = (
            {k: v for k, v in provenance["software"].items() if v}
            if (provenance.get("software"))
            else {}
        )
        processor = {
            "name": provenance["producer"]["name"],
            "roles": ["processor"],
            "processing:datetime": to_datetime(provenance["created"]),
            "processing:lineage": lineage(provenance),
        }
        if software:
            processor["processing:software"] = software
        result.setdefault("providers", []).append(processor)

    if infos:
        first = infos[min(infos)]
        documented = merge_columns(
            [name for name, _ in first.columns], first.documented, meta.get("columns")
        )
        result["table:columns"] = []
        for name, type_ in first.columns:
            column = {"name": name, "type": type_}
            if name in documented:
                column["description"] = documented[name]["description"]
            result["table:columns"].append(column)
        result["table:row_count"] = sum(i.row_count for i in infos.values())
    if editions:
        result["cataloghelpers:editions"] = editions
    keys = dataset.partition_keys()
    if keys:
        result["cataloghelpers:partition_keys"] = keys
        result["cataloghelpers:partitions"] = len(dataset.partitions())
        declared = partitioning(meta)
        if declared:
            result["cataloghelpers:partitioning"] = {
                k: {"column": column, "transform": name}
                for k, (column, name) in declared.items()
            }
    data_files = [
        f
        for f in files
        if f.name not in CATALOG_FILES
        and f.relative_to(dataset.path).as_posix() not in documentation
    ]
    latest = dataset.latest_snapshot()
    if latest is not None:
        result["cataloghelpers:snapshot"] = latest.number
        if latest.schema_version is not None:
            result["cataloghelpers:schema_version"] = latest.schema_version
    result["cataloghelpers:files"] = len(data_files)
    result["cataloghelpers:size"] = sum(f.stat().st_size for f in data_files)

    if len(files) <= MAX_ASSETS:
        assets = {}
        for f in files:
            relative = f.relative_to(dataset.path)
            if relative.name == "collection.json":
                continue
            asset = {"href": "./" + _href(*relative.parts)}
            media_type = MEDIA_TYPES.get(f.suffix.lower())
            if relative.name == "README.md":
                media_type = "text/markdown"
            if media_type:
                asset["type"] = media_type
            is_doc = relative.as_posix() in documentation or relative.name in (
                "metadata.yaml",
                "README.md",
            )
            asset["roles"] = ["metadata"] if is_doc else ["data"]
            asset["file:size"] = f.stat().st_size
            if f in infos:
                asset["table:row_count"] = infos[f].row_count
                block = infos[f].provenance
                if block is not None and not ph.validate(block):
                    asset["processing:datetime"] = to_datetime(block["created"])
            assets[relative.as_posix()] = asset
        result["assets"] = assets
    return result


def theme_catalog(theme: str, children: list[Dataset]) -> dict:
    """The STAC catalog of a theme, linking to its collections."""
    links = [
        {"rel": "root", "href": "../catalog.json", "type": "application/json"},
        {"rel": "parent", "href": "../catalog.json", "type": "application/json"},
    ]
    for d in children:
        links.append(
            {
                "rel": "child",
                "href": "./"
                + _href(d.category.value, d.path.name)
                + "/collection.json",
                "type": "application/json",
                "title": d.name,
            }
        )
    return {
        "type": "Catalog",
        "stac_version": STAC_VERSION,
        "id": theme,
        "title": theme,
        "description": f"Datasets of the theme {theme}.",
        "links": links,
    }


def root_catalog(themes: dict[str, str], description: str) -> dict:
    """The STAC catalog of the root; ``themes`` maps names to folder names."""
    links = [{"rel": "root", "href": "./catalog.json", "type": "application/json"}]
    for theme, folder in themes.items():
        links.append(
            {
                "rel": "child",
                "href": "./" + _href(folder) + "/catalog.json",
                "type": "application/json",
                "title": theme,
            }
        )
    return {
        "type": "Catalog",
        "stac_version": STAC_VERSION,
        "id": "catalog",
        "description": description,
        "links": links,
    }


def write_json(path: Path, data: dict) -> Path:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path
