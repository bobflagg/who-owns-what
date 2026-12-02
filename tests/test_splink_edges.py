import importlib.util
import sys
import types

import networkx as nx
import pytest

from portfoliograph.graph import ConnectedLandlordRow


@pytest.fixture
def splink_edges(monkeypatch):
    # nlr isn't on PyPI, so stand in a stub module when it's missing.
    stubbed = "nlr" not in sys.modules and importlib.util.find_spec("nlr") is None
    if stubbed:
        stub = types.ModuleType("nlr")
        stub.__dict__.update(normalize_name=None, owner_index=None)
        monkeypatch.setitem(sys.modules, "nlr", stub)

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
        monkeypatch.setattr(splink_edges, "owner_index", lambda conn: owners)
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
        name_match_info=[],
        bizaddr_match_info=[],
    )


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
