"""The code of the tutorials runs as written.

The ```python blocks of each page of ``docs/tutorials`` run one after the
other, in an empty folder. Blocks needing other packages (urbandata-fr,
DuckDB) are written as ``{code-block}`` directives and are not run.
"""

import re
from pathlib import Path

import pytest

TUTORIALS = Path(__file__).parents[1] / "docs" / "tutorials"
BLOCK = re.compile(r"^```python\n(.*?)^```", re.MULTILINE | re.DOTALL)
PAGES = sorted(p for p in TUTORIALS.glob("*.md") if p.name != "index.md")


def test_pages_found():
    assert len(PAGES) == 6


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.stem)
def test_tutorial(page, tmp_path, monkeypatch, capsys):
    if page.stem == "views":
        for name in ("geopandas", "pyogrio", "shapely", "pyproj"):
            pytest.importorskip(name)
    monkeypatch.chdir(tmp_path)
    blocks = BLOCK.findall(page.read_text(encoding="utf-8"))
    assert blocks
    namespace = {"__name__": f"tutorial_{page.stem}"}
    for i, code in enumerate(blocks, 1):
        exec(compile(code, f"{page.name}, block {i}", "exec"), namespace)
