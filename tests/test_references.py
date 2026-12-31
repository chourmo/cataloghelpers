"""Columns of identifiers: declaration, check by the snapshots and by check()."""

import warnings

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cataloghelpers import REFERENCE_TYPES, Catalog, NotFoundError, ReferenceCheckError
from cataloghelpers.references import ARRONDISSEMENTS

META = """\
metadata_version: 1
title: Test
description: Test.
license: etalab-2.0
providers: [{name: Producer}]
columns:
"""


@pytest.fixture
def catalog(tmp_path):
    catalog = Catalog(tmp_path / "catalog", create=True)
    catalog.create_theme("Areas")
    return catalog


def write(catalog, name, values, declaration, *, edition=None, category="data"):
    """A dataset of one column ``id``."""
    try:
        dataset = catalog.dataset("Areas", category, name)
    except NotFoundError:
        dataset = catalog.create_dataset("Areas", category, name)
    folder = dataset.path / (f"edition={edition}" if edition else "")
    folder.mkdir(exist_ok=True)
    if not isinstance(values, pa.Array):
        values = pa.array(values)
    pq.write_table(pa.table({"id": values}), folder / f"{name}.parquet")
    text = f"{META}  id: {{description: Test, {declaration}}}\n"
    dataset.metadata_path.write_text(text, encoding="utf-8")
    return dataset


@pytest.fixture
def communes(catalog):
    """Two editions: 13002 was merged in 2026."""
    write(catalog, "communes", ["13055", "13001", "13002"], "defines: commune",
          edition="2025-01-01")  # fmt: skip
    return write(catalog, "communes", ["13055", "13001"], "defines: commune",
                 edition="2026-01-01")  # fmt: skip


def problems(dataset):
    return [i.message for i in dataset.check() if i.rule == "references"]


@pytest.mark.parametrize(
    ("type_", "valid", "invalid"),
    [
        ("commune", ["13055", "2A004", "97101", "99138"], ["1001", "13201", "13055 "]),
        ("commune_arrondissement", ["13201", "13001"], ["13055", "75056"]),
        ("commune_or_arrondissement", ["13201", "13055"], ["marseille"]),
        ("department", ["13", "2B", "974"], ["1", "20A", "131"]),
        ("region", ["93", "01"], ["PACA"]),
        ("epci", ["200054807", "CSZ", "ZZZZZZZZZ"], ["20005480"]),
        ("iris", ["132010101", "2A0040101", "13201_IND"], ["13201", "13201_XX"]),
        ("troncon_bdtopo", ["TRONROUT0000000001234567"], ["1234567", "BATIMENT01"]),
        ("batiment_bdtopo", ["BATIMENT0000000001234567"], ["bat"]),
        ("batiment_rnb", ["ABCD1234EF56"], ["ABCD-1234-EF56"]),
        ("voie_ban", ["13201_1234", "30276_B022", "13201_a1b2c3"], ["1234"]),
        (
            "adresse_ban",
            ["13201_1234_00012", "13201_1234_00012_bis", "13201_a1b2c3_00001_a_b"],
            ["13201_1234", "12 rue"],
        ),
    ],
)
def test_formats(catalog, type_, valid, invalid):
    dataset = write(catalog, "good", [*valid, None], f"reference: {type_}")
    (entry,) = dataset.write_snapshot().references
    assert (entry["values"], entry["invalid"]) == (len(valid), 0)
    assert problems(dataset) == []
    for value in invalid:
        dataset = write(catalog, "bad", [valid[0], value], f"reference: {type_}")
        with pytest.raises(ReferenceCheckError, match=f"not of type {type_}, as"):
            dataset.write_snapshot()
        assert dataset.snapshots() == []


def test_every_type_is_tested():
    tested = {p[0] for p in test_formats.pytestmark[0].args[1]}
    assert tested == set(REFERENCE_TYPES)


def test_integers_and_lists(catalog, communes):
    """Integers lost their zeros, or the prefix of the BD TOPO."""
    ids = pa.array([[13001, 1], None, []], pa.list_(pa.int32()))
    dataset = write(catalog, "a", ids, "reference: commune")
    with pytest.warns(UserWarning, match="1 of 2 values are not in .* '00001'"):
        dataset.write_snapshot()
    write(catalog, "a", [5, 123456789], "reference: troncon_bdtopo").write_snapshot(
        allow_schema_change=True
    )
    for values, type_ in (([-5], "troncon_bdtopo"), ([5], "voie_ban"), ([1.0], "epci")):
        with pytest.raises(ReferenceCheckError, match="'id'"):
            write(catalog, "b", values, f"reference: {type_}").write_snapshot()


def test_unknown_identifiers(catalog, communes):
    codes = ["13001", "13002", "13055"]
    now = write(catalog, "now", codes, "reference: commune")
    with pytest.warns(UserWarning, match="1 of 3 .*2026-01-01.*'13002'"):
        (entry,) = now.write_snapshot().references
    assert entry["unknown_examples"] == ["13002"]
    assert entry["datasets"] == [{"dataset": communes.ref, "edition": "2026-01-01"}]
    assert problems(now) == []  # known since the snapshot

    # the edition of the same year
    then = "reference: commune, reference_edition: '2025'"
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        (entry,) = write(catalog, "then", codes, then).write_snapshot().references
    assert (entry["edition"], entry["unknown"]) == ("2025", 0)


def test_arrondissements_of_the_communes(catalog, communes):
    """Known when their commune is: those of Paris are not in this dataset."""
    codes = ["13201", "13216", "75101", "13001"]
    dataset = write(catalog, "a", codes, "reference: commune_arrondissement")
    with pytest.warns(UserWarning, match="1 of 4 .*'75101'"):
        dataset.write_snapshot()
    hint = "13201', a municipal arrondissement"
    with pytest.raises(ReferenceCheckError, match=hint):
        write(catalog, "a", ["13201"], "reference: commune").write_snapshot()
    assert [len(c) for c in ARRONDISSEMENTS.values()] == [16, 9, 20]


def test_foreign_countries(catalog, communes):
    """Their codes are not communes: accepted, and not said to be unknown."""
    for type_ in ("commune", "commune_arrondissement", "commune_or_arrondissement"):
        dataset = write(catalog, "a", ["99138", "13001"], f"reference: {type_}")
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            (entry,) = dataset.write_snapshot().references
        assert (entry["values"], entry["invalid"], entry["unknown"]) == (2, 0, 0)


def test_definitions(catalog, communes):
    """One row per identifier, in each edition."""
    (entry,) = communes.write_snapshot().references
    assert (entry["values"], entry["nulls"], entry["duplicates"]) == (3, 0, 0)
    assert problems(communes) == []
    twice = write(catalog, "twice", ["13001", "13001", None], "defines: commune")
    with pytest.raises(ReferenceCheckError) as error:
        twice.write_snapshot()
    assert error.value.problems == [
        "'id' defines commune: 1 null(s)",
        "'id' defines commune: 1 repeated value(s)",
    ]


def test_type_defined_by_a_dataset(catalog):
    trees = write(catalog, "trees", ["a", "b"], "defines: tree")
    cuts = write(catalog, "cuts", ["a", "c"], "reference: tree")
    trees.write_snapshot()
    with pytest.warns(UserWarning, match="'id' .tree.: 1 of 2"):
        cuts.write_snapshot()
    assert problems(trees) == problems(cuts) == []
    typo = write(catalog, "typo", ["a"], "reference: tre")
    typo.write_snapshot()
    assert problems(typo) == ["'id': unknown type 'tre', defined by no dataset."]


def test_check_needs_a_snapshot(catalog):
    dataset = write(catalog, "a", ["13001"], "reference: commune")
    unchecked = "Identifiers not checked: id; use write_snapshot()."
    assert problems(dataset) == [unchecked]
    dataset.write_snapshot()
    assert problems(dataset) == []
    # another declaration since the snapshot
    write(catalog, "a", ["13001"], "reference: commune_arrondissement")
    assert problems(dataset) == [unchecked]


def test_invalid_references_accepted(catalog):
    dataset = write(catalog, "a", ["13201", "x"], "reference: commune")
    dataset.write_snapshot(allow_invalid_references=True)
    (message,) = problems(dataset)
    assert message.startswith("'id': 2 value(s) that are not of type commune")


def test_without_reference(catalog):
    dataset = write(catalog, "a", ["x"], "unit: m")
    assert dataset.write_snapshot().references == []
    assert "references" not in dataset.latest_snapshot().data
    assert problems(dataset) == []


def test_readme(catalog, communes):
    text = "reference: commune, reference_edition: '2026'"
    assert "Test (`commune`, 2026)" in write(catalog, "a", ["1"], text).readme()
    assert "Test (defines `commune`)" in communes.readme()
