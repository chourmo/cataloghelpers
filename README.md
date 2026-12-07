# cataloghelpers

Helpers for a simple directory-based data catalog laid out as
`<root>/<theme>/<Sources|Data>/<files>`.

```python
from cataloghelpers import Catalog

cat = Catalog("my_catalog")
cat.create_theme("roads")
cat.add_file("roads", "sources", "raw.csv")
cat.list_files("roads", "sources")
```

## Install

```bash
pixi add --channel https://prefix.dev/urbandev cataloghelpers
```
