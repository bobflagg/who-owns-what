import json
import sys
from typing import Any, Dict, List

import pytest
from psycopg2.extras import DictCursor

from build_local_tables import main, sql_file, table_names
from portfoliograph.curated import (
    CURATED_WEIGHT,
    CuratedEntry,
    CuratedList,
    curated_pairs,
    load_curated,
    match_curated,
    report_splits,
)
from portfoliograph.graph import ConnectedLandlordRow
from portfoliograph.table import populate_portfolios_table
from tests import masktest_tables

ENTRY: Dict[str, Any] = {
    "id": "pat-doe",
    "label": "Pat Doe",
    "names": ["PAT DOE", "PATRICK DOE"],
    "evidence": "Made up for the tests.",
}


def write(tmp_path, content):
    path = tmp_path / "curated.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content))
    return path


def entry(entry_id="pat-doe", names=("PAT DOE",), bbls=()):
    return CuratedEntry(entry_id, "Label", frozenset(names), "Why", frozenset(bbls))


def contact(nodeid, name, bbls=()):
    return ConnectedLandlordRow(nodeid, name, "1 MAIN STREET", list(bbls))


def test_shipped_file_loads():
    load_curated()


def test_valid_file_loads(tmp_path):
    raw = {**ENTRY, "names": [" pat   doe "], "bbls": ["1000000001"]}
    curated = load_curated(write(tmp_path, {"owners": [raw]}))
    assert curated.source_file == str(tmp_path / "curated.json")
    [loaded] = curated.entries
    assert loaded.names == {"PAT DOE"}
    assert loaded.bbls == {"1000000001"}


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        [],
        {},
        {"owners": {}},
        {"owners": [], "extra": 1},
        {"owners": ["pat-doe"]},
        {"owners": [{k: v for k, v in ENTRY.items() if k != "id"}]},
        {"owners": [{**ENTRY, "id": " "}]},
        {"owners": [{**ENTRY, "label": ""}]},
        {"owners": [{**ENTRY, "evidence": ""}]},
        {"owners": [{**ENTRY, "names": []}]},
        {"owners": [{**ENTRY, "names": "PAT DOE"}]},
        {"owners": [{**ENTRY, "names": [""]}]},
        {"owners": [{**ENTRY, "bbl": ["1000000001"]}]},
        {"owners": [{**ENTRY, "bbls": ["1-00000-0001"]}]},
        {"owners": [{**ENTRY, "bbls": [1000000001]}]},
        {"owners": [ENTRY, ENTRY]},
    ],
)
def test_malformed_files_are_rejected(tmp_path, content):
    with pytest.raises(ValueError):
        load_curated(write(tmp_path, content))


def test_names_are_matched_ignoring_case_and_spacing():
    contacts = [contact(1, "Pat  Doe"), contact(2, "PAT DOE "), contact(3, "PAT ROE")]
    assert match_curated(contacts, [entry()]) == {"pat-doe": [1, 2]}


def test_bbls_narrow_the_match():
    contacts = [
        contact(1, "PAT DOE", ["1000000001", "1000000002"]),
        contact(2, "PAT DOE", ["1000000003"]),
        contact(3, "PAT ROE", ["1000000001"]),
    ]
    matches = match_curated(contacts, [entry(bbls=["1000000002"])])
    assert matches == {"pat-doe": [1]}


def test_a_name_alone_may_not_match_too_many_nodes():
    contacts = [contact(i, "PAT DOE", ["1000000001"]) for i in range(16)]
    assert len(match_curated(contacts[:15], [entry()])["pat-doe"]) == 15
    with pytest.raises(ValueError, match="'pat-doe' matches 16 nodes"):
        match_curated(contacts, [entry()])
    narrowed = match_curated(contacts, [entry(bbls=["1000000001"])])
    assert len(narrowed["pat-doe"]) == 16


@pytest.mark.parametrize("nodes, warns", [(0, True), (1, True), (2, False)])
def test_entries_that_link_nothing_warn(nodes, warns, capsys):
    match_curated([contact(i, "PAT DOE") for i in range(nodes)], [entry()])
    output = capsys.readouterr().out
    assert f"matches {nodes} nodes" in output
    assert ("links nothing" in output) is warns


def test_pairs_are_ordered_and_unique():
    matches: Dict[str, List[int]] = {"a": [3, 1, 2], "b": [2, 1], "c": [4], "d": []}
    assert curated_pairs(matches) == [(1, 2), (1, 3), (2, 3)]


@pytest.mark.parametrize("step", ["bldgs", "landlords"])
def test_curated_is_rejected_for_other_steps(step, monkeypatch, capsys):
    argv = ["x", step, "--suffix", "_x", "--curated"]
    monkeypatch.setattr(sys, "argv", argv + ["--database-url", "postgres://unused"])
    with pytest.raises(SystemExit):
        main()
    assert "--curated is only for these steps" in capsys.readouterr().err


@pytest.mark.parametrize("content", ["{not json", None])
def test_bad_file_fails_before_connecting(content, tmp_path, monkeypatch, capsys):
    path = tmp_path / "curated.json"
    if content is not None:
        path.write_text(content)

    def connect(url):
        raise AssertionError("connected")

    monkeypatch.setattr("psycopg2.connect", connect)
    argv = ["x", "edges", "--suffix", "_x", "--database-url", "postgres://unused"]
    monkeypatch.setattr(sys, "argv", argv + ["--curated", str(path)])
    with pytest.raises(SystemExit):
        main()
    assert "curated.json" in capsys.readouterr().err


# Nodes 1 and 2 match by name; node 3 matches nothing.
ROWS = [
    ("PAT DOE", "26 DELAVAN STREET", "", "11231"),
    ("PAT DOE", "26 DELAVAN STREET", "1", "11231"),
    ("PATRICK DOE", "99 OTHER AVENUE", "", "10001"),
]
CURATED = CuratedList("test.json", [entry(names=["PAT DOE", "PATRICK DOE"])])


def curated_graph(cur, curated):
    return masktest_tables.graph(
        cur,
        masktest_tables.WATCHLINE_EDGES,
        curated=curated,
        curated_nodes_table=masktest_tables.CURATED_NODES,
    )


def curated_nodes(cur):
    cur.execute(f"SELECT * FROM {masktest_tables.CURATED_NODES} ORDER BY nodeid")
    return [tuple(row) for row in cur.fetchall()]


def test_curated_edges_join_nodes_without_splink(db):
    with db.connect() as conn:
        cur = conn.cursor(cursor_factory=DictCursor)
        masktest_tables.create_connections(cur, ROWS)
        wow = masktest_tables.graph(cur, masktest_tables.EDGES)
        watchline = curated_graph(cur, CURATED)
        nodes = curated_nodes(cur)
        without = curated_graph(cur, None)
        nodes_without = curated_nodes(cur)
        conn.rollback()

    # Curation outranks the name and address edges between nodes 1 and 2.
    assert {(a, b): data for a, b, data in watchline.edges(data=True)} == {
        pair: {"type": "curated", "weight": CURATED_WEIGHT}
        for pair in [(1, 2), (1, 3), (2, 3)]
    }
    assert nodes == [
        ("pat-doe", "Label", "Why", nodeid, "test.json") for nodeid in [1, 2, 3]
    ]
    assert [kind for _, _, kind in wow.edges(data="type")] == ["name"]
    assert list(without.edges(data=True)) == list(wow.edges(data=True))
    assert nodes_without == []


def test_curated_edges_need_a_nodes_table():
    with pytest.raises(ValueError):
        masktest_tables.populate_edges_table(None, curated=CURATED)


@pytest.mark.parametrize("too_big, splits", [(False, []), (True, [("pat-doe", 2)])])
def test_split_entries_are_reported(db, monkeypatch, too_big, splits):
    portfolios = "watchline_portfolios_masktest"
    if too_big:
        # Stand in for Louvain cutting node 3 off.
        monkeypatch.setattr(
            "portfoliograph.graph.iter_split_graph",
            lambda g: iter([(1, g.subgraph([1, 2])), (1, g.subgraph([3]))]),
        )
    with db.connect() as conn:
        cur = conn.cursor(cursor_factory=DictCursor)
        masktest_tables.create_connections(cur, ROWS)
        curated_graph(cur, CURATED)
        names = {**table_names("_masktest"), "wow_portfolios": portfolios}
        cur.execute(sql_file("create_portfolios_table.sql", names))
        populate_portfolios_table(
            conn,
            table=portfolios,
            edges_table=masktest_tables.WATCHLINE_EDGES,
            connections_table=masktest_tables.CONNECTIONS,
        )
        found = report_splits(cur, masktest_tables.CURATED_NODES, portfolios)
        conn.rollback()
    assert found == splits
