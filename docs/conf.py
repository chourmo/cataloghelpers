"""Sphinx configuration of the cataloghelpers documentation"""

from importlib.metadata import version as _version

project = "cataloghelpers"
author = "chourmo"
copyright = "chourmo"
release = _version("cataloghelpers")
version = ".".join(release.split(".")[:2])

extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.napoleon",
    "myst_parser",
]

source_suffix = {".rst": "restructuredtext", ".md": "markdown"}
exclude_patterns = ["_build"]

# docstrings in the Google style (Args, Returns, Raises)
napoleon_google_docstring = True
napoleon_numpy_docstring = False
autodoc_typehints = "signature"
autodoc_member_order = "bysource"

# the README is included in the home page
myst_heading_anchors = 3
suppress_warnings = ["myst.xref_missing"]

html_theme = "pydata_sphinx_theme"
html_title = f"cataloghelpers {release}"
html_theme_options = {
    "github_url": "https://github.com/chourmo/cataloghelpers",
    "navigation_with_keys": False,
}
