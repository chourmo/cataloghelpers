# cataloghelpers

Helpers for a simple directory-based data catalog laid out as
`<root>/<theme>/<Sources|Data>/<files>`.

```python
from cataloghelpers import Catalog

cat = Catalog("my_catalog", create=True)
cat.create_theme("roads")
cat.add_file("roads", "sources", "raw.csv")
cat.list_files("roads", "sources")

# where to write a result; the file is written by any library
path = cat.write_path("roads", "data", "2026/roads.parquet")
```

Theme and category names are compared in Unicode NFC and without case, so
`"périmètres"` finds a `Périmètres` folder whatever the normalization of its name
on disk.

## Default catalog

`Catalog.default()` opens the catalog whose root is given by the
`CATALOGHELPERS_ROOT` environment variable, or else by the `root` key of
`~/.config/cataloghelpers/config.toml`:

```toml
root = "~/Data"
```

The configuration file is the simplest choice for notebooks: applications
started from a desktop (an editor, marimo) may not see the variables set in a
shell profile.

## Install

```bash
pixi add --channel https://prefix.dev/urbandev cataloghelpers
```
