import importlib.util
import sys
import types

import networkx as nx
import pytest
from psycopg2.extras import DictCursor

from . import masktest_tables

from portfoliograph.graph import ConnectedLandlordRow


@pytest.fixture
def splink_edges(monkeypatch):
    # nlr isn't on PyPI, so stand in a stub module when it's missing.
    stubbed = "nlr" not in sys.modules and importlib.util.find_spec("nlr") is None
    if stubbed:
        stub = types.ModuleType("nlr")
        stub.__dict__.update(normalize_name=None, owner_index=None)
        monkeypatch.setitem(sys.modules, "nlr", stub)
        resolve = types.ModuleType("nlr.resolve")
        resolve.__dict__.update(DEFAULT_THRESHOLD=0.999)
        monkeypatch.setitem(sys.modules, "nlr.resolve", resolve)
        splink_source = types.ModuleType("nlr.splink_source")
        splink_source.__dict__.update(AGGREGATOR_DEGREE=25)
        monkeypatch.setitem(sys.modules, "nlr.splink_source", splink_source)

    from portfoliograph import splink_edges as module

    yield module

    if stubbed:
        # Don't leave a module bound to the stub cached for other tests.
        sys.modules.pop("portfoliograph.splink_edges", None)
        vars(sys.modules["portfoliograph"]).pop("splink_edges", None)


@pytest.fixture
def run(splink_edges, monkeypatch):
    """Add splink edges to a graph of `contacts`, resolving owners from `owners`."""

    def _run(contacts, owners, g=None):
        monkeypatch.setattr(splink_edges, "owner_index", lambda conn, **kwargs: owners)
        monkeypatch.setattr(splink_edges, "normalize_name", str.upper)
        if g is None:
            g = nx.Graph()
            g.add_nodes_from(c.nodeid for c in contacts)
        added = splink_edges.add_to_graph(g, contacts, conn=None)
        return g, added

    return _run


def contact(nodeid, name, bbls):
    return ConnectedLandlordRow(
        nodeid=nodeid,
        name=name,
        bizaddr=f"{nodeid} MAIN ST",
        bbls=bbls,
    )


@pytest.mark.parametrize(
    "options",
    [
        {},
        {
            "threshold": 0.5,
            "feedback": False,
            "mask_hubs": False,
            "aggregator_degree": 7,
        },
    ],
)
def test_options_are_passed_to_owner_index(splink_edges, monkeypatch, options):
    calls = []

    def fake_owner_index(conn, **kwargs):
        calls.append((conn, kwargs))
        return {}

    monkeypatch.setattr(splink_edges, "owner_index", fake_owner_index)
    conn = object()

    splink_edges.add_to_graph(nx.Graph(), [], conn, **options)

    defaults = {
        "threshold": splink_edges.DEFAULT_THRESHOLD,
        "feedback": True,
        "mask_hubs": True,
        "aggregator_degree": splink_edges.AGGREGATOR_DEGREE,
    }
    assert calls == [(conn, {**defaults, **options})]


def test_same_owner_nodes_get_one_splink_edge(run):
    contacts = [contact(1, "pat doe", ["a"]), contact(2, "patrick doe", ["b"])]
    owners = {("PAT DOE", "a"): 100, ("PATRICK DOE", "b"): 100}

    g, added = run(contacts, owners)

    assert added == 1
    assert list(g.edges(data=True)) == [(1, 2, {"type": "splink", "weight": 10.0})]


def test_namesakes_with_different_owners_get_no_edge(run):
    contacts = [contact(1, "pat doe", ["a"]), contact(2, "pat doe", ["b"])]
    owners = {("PAT DOE", "a"): 100, ("PAT DOE", "b"): 200}

    g, added = run(contacts, owners)

    assert added == 0
    assert g.number_of_edges() == 0


def test_unmapped_nodes_get_no_edge(run):
    contacts = [
        contact(1, "pat doe", ["a"]),
        contact(2, "sam roe", ["b"]),
        contact(3, "lee poe", ["c"]),
    ]
    owners = {("PAT DOE", "a"): 100}

    g, added = run(contacts, owners)

    assert added == 0
    assert g.number_of_edges() == 0


def test_no_duplicate_edges_are_added(run):
    contacts = [contact(i, "pat doe", [bbl]) for i, bbl in enumerate("abc", 1)]
    owners = {("PAT DOE", bbl): 100 for bbl in "abc"}
    g = nx.Graph()
    g.add_edge(2, 1, type="name", weight=1.5)

    g, added = run(contacts, owners, g)

    assert added == 2
    assert g.number_of_edges() == 3
    assert g.edges[1, 2] == {"type": "name", "weight": 1.5}

    g, added = run(contacts, owners, g)

    assert added == 0
    assert g.number_of_edges() == 3


def test_masked_pair_is_a_splink_pair_only_on_the_watchline_side(
    db, splink_edges, monkeypatch
):
    owners = {("PAT DOE", "0000000000"): 100, ("PATRICK DOE", "0000000001"): 100}
    monkeypatch.setattr(splink_edges, "owner_index", lambda conn, **kwargs: owners)
    monkeypatch.setattr(splink_edges, "normalize_name", str.upper)

    with db.connect() as conn:
        cur = conn.cursor(cursor_factory=DictCursor)
        masktest_tables.create_connections(
            cur,
            [
                ("PAT DOE", "575 FIFTH AVENUE", "", "10017"),
                ("PATRICK DOE", "575 FIFTH AVENUE", "", "10017"),
            ],
        )
        wow = masktest_tables.graph(cur, masktest_tables.EDGES)
        watchline = masktest_tables.graph(
            cur,
            masktest_tables.WATCHLINE_EDGES,
            mask_addresses=True,
            add_splink_edges=True,
        )
        conn.rollback()

    assert [kind for _, _, kind in wow.edges(data="type")] == ["bizaddr"]
    assert list(watchline.edges(data=True)) == [
        (1, 2, {"type": "splink", "weight": splink_edges.SPLINK_WEIGHT})
    ]
