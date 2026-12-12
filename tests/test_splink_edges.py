import importlib.util
import sys
import types
from types import SimpleNamespace

import pandas as pd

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
        stub.__dict__.update(
            normalize_name=None, owner_maps=None, resolve_entities=None
        )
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
    """Resolve `contacts` with owners `base`, and the feedback merges in `trace`."""

    def _run(contacts, base, trace=None, **kwargs):
        res = SimpleNamespace(trace=feedback_trace() if trace is None else trace)
        monkeypatch.setattr(splink_edges, "resolve_entities", lambda conn, **kw: res)
        monkeypatch.setattr(
            splink_edges,
            "owner_maps",
            lambda r: (base, base),
        )
        monkeypatch.setattr(splink_edges, "normalize_name", str.upper)
        return splink_edges.owner_edges(contacts, conn=None, **kwargs)

    return _run


def feedback_trace(left=None, right=None, corps=(), outcome="accepted"):
    rows = [] if left is None else [(left, right, outcome, None, list(corps))]
    return {
        "feedback": pd.DataFrame(
            rows,
            columns=[
                "base_cluster_l",
                "base_cluster_r",
                "outcome",
                "reason",
                "shared_corps",
            ],
        )
    }


def contact(nodeid, name, bbls):
    return ConnectedLandlordRow(
        nodeid=nodeid,
        name=name,
        bizaddr=f"{nodeid} MAIN ST",
        bbls=bbls,
    )


@pytest.mark.parametrize(
    "options, feedback",
    [
        ({}, True),
        ({"company": False}, False),
        ({"threshold": 0.5, "mask_hubs": False, "aggregator_degree": 7}, True),
    ],
)
def test_options_are_passed_to_resolve_entities(
    splink_edges, monkeypatch, options, feedback
):
    calls = []

    def fake_resolve_entities(conn, **kwargs):
        calls.append((conn, kwargs))
        return SimpleNamespace(trace=None)

    monkeypatch.setattr(splink_edges, "resolve_entities", fake_resolve_entities)
    monkeypatch.setattr(splink_edges, "owner_maps", lambda res: ({}, {}))
    conn = object()
    monkeypatch.setattr(splink_edges, "_merges", lambda trace, blocked: [])

    splink_edges.owner_edges([], conn, **options)

    defaults = {
        "threshold": splink_edges.DEFAULT_THRESHOLD,
        "mask_hubs": True,
        "aggregator_degree": splink_edges.AGGREGATOR_DEGREE,
    }
    expected = {k: v for k, v in options.items() if k != "company"}
    assert calls == [
        (conn, {**defaults, **expected, "feedback": feedback, "capture": feedback})
    ]


def test_same_owner_nodes_get_one_splink_edge(run):
    contacts = [contact(1, "pat doe", ["a"]), contact(2, "patrick doe", ["b"])]
    owners = {("PAT DOE", "a"): 100, ("PATRICK DOE", "b"): 100}

    found = run(contacts, owners)
    assert (found.splink, found.company) == ([(1, 2)], [])


def test_namesakes_with_different_owners_get_no_edge(run):
    contacts = [contact(1, "pat doe", ["a"]), contact(2, "pat doe", ["b"])]
    owners = {("PAT DOE", "a"): 100, ("PAT DOE", "b"): 200}

    found = run(contacts, owners)
    assert (found.splink, found.company) == ([], [])


def test_unmapped_nodes_get_no_edge(run):
    contacts = [
        contact(1, "pat doe", ["a"]),
        contact(2, "sam roe", ["b"]),
        contact(3, "lee poe", ["c"]),
    ]

    found = run(contacts, {("PAT DOE", "a"): 100})
    assert (found.splink, found.company) == ([], [])


def test_every_pair_of_an_owner_is_an_edge_once(run):
    contacts = [contact(i, "pat doe", [bbl]) for i, bbl in enumerate("abc", 1)]
    owners = {("PAT DOE", bbl): 100 for bbl in "abc"}

    found = run(contacts, owners)
    assert (found.splink, found.company) == ([(1, 2), (1, 3), (2, 3)], [])


def test_corporation_only_links_are_company_edges(run):
    contacts = [
        contact(1, "pat doe", ["a"]),
        contact(2, "patrick doe", ["b"]),
        contact(3, "pat doe", ["c"]),
    ]
    base = {("PAT DOE", "a"): 1, ("PATRICK DOE", "b"): 1, ("PAT DOE", "c"): 3}

    # 1-2 were already one owner; 3 joined them only through a shared corporation.
    found = run(contacts, base, trace=feedback_trace(1, 3, ["CORP A"]))
    assert (found.splink, found.company) == ([(1, 2)], [(1, 3), (2, 3)])
    # Every node of both owners that the corporation joined.
    assert found.corporations == [("CORP A", n) for n in (1, 2, 3)]


def test_a_merge_of_only_blocked_corporations_makes_no_company_edges(run):
    contacts = [contact(1, "pat doe", ["a"]), contact(2, "pat doe", ["b"])]
    base = {("PAT DOE", "a"): 1, ("PAT DOE", "b"): 2}
    trace = feedback_trace(1, 2, ["SERVICER"])

    found = run(contacts, base, trace=trace, blocked=frozenset({"SERVICER"}))

    assert (found.company, found.corporations) == ([], [])


def test_a_merge_keeps_its_unblocked_corporations(run):
    contacts = [contact(1, "pat doe", ["a"]), contact(2, "pat doe", ["b"])]
    base = {("PAT DOE", "a"): 1, ("PAT DOE", "b"): 2}
    trace = feedback_trace(1, 2, ["SERVICER", "REAL CORP"])

    found = run(contacts, base, trace=trace, blocked=frozenset({"SERVICER"}))

    assert found.company == [(1, 2)]
    assert found.corporations == [("REAL CORP", 1), ("REAL CORP", 2)]


def test_chained_merges_link_every_owner_in_the_chain(run):
    contacts = [contact(i, "pat doe", [bbl]) for i, bbl in enumerate("abc", 1)]
    base = {("PAT DOE", bbl): i for i, bbl in enumerate("abc", 1)}
    trace = feedback_trace(1, 2, ["X"])
    trace["feedback"].loc[1] = [2, 3, "accepted", None, ["Y"]]

    assert run(contacts, base, trace=trace).company == [(1, 2), (1, 3), (2, 3)]

    # With the first link blocked only 2 and 3 are left together.
    found = run(contacts, base, trace=trace, blocked=frozenset({"X"}))
    assert found.company == [(2, 3)]


def test_rejected_merges_make_no_company_edges(run):
    contacts = [contact(1, "pat doe", ["a"]), contact(2, "pat doe", ["b"])]
    base = {("PAT DOE", "a"): 1, ("PAT DOE", "b"): 2}
    trace = feedback_trace(1, 2, ["X"], outcome="rejected")

    assert run(contacts, base, trace=trace).company == []


def test_without_company_there_are_no_company_edges(run):
    contacts = [contact(1, "pat doe", ["a"]), contact(2, "pat doe", ["b"])]
    base = {("PAT DOE", "a"): 1, ("PAT DOE", "b"): 2}

    found = run(contacts, base, company=False)
    assert (found.splink, found.company, found.corporations) == ([], [], [])


def test_masked_pair_is_a_splink_pair_only_on_the_watchline_side(
    db, splink_edges, monkeypatch
):
    owners = {("PAT DOE", "0000000000"): 100, ("PATRICK DOE", "0000000001"): 100}
    monkeypatch.setattr(splink_edges, "resolve_entities", lambda conn, **kw: None)
    monkeypatch.setattr(splink_edges, "owner_maps", lambda res: (owners, owners))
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


def test_company_edges_are_written_and_need_splink(db, splink_edges, monkeypatch):
    owners = {("PAT DOE", "0000000000"): 100, ("SAM ROE", "0000000001"): 200}
    trace = feedback_trace(100, 200, ["SHARED CORP"])
    monkeypatch.setattr(
        splink_edges,
        "resolve_entities",
        lambda conn, **kw: SimpleNamespace(trace=trace),
    )
    monkeypatch.setattr(
        splink_edges,
        "owner_maps",
        lambda res: (owners, {key: 100 for key in owners}),
    )
    monkeypatch.setattr(splink_edges, "normalize_name", str.upper)

    with db.connect() as conn:
        cur = conn.cursor(cursor_factory=DictCursor)
        masktest_tables.create_connections(
            cur,
            [
                ("PAT DOE", "1 MAIN STREET", "", "10001"),
                ("SAM ROE", "2 OAK STREET", "", "10002"),
            ],
        )
        graph = masktest_tables.graph(
            cur,
            masktest_tables.WATCHLINE_EDGES,
            add_splink_edges=True,
            add_company_edges=True,
            company_nodes_table=masktest_tables.COMPANY_NODES,
        )
        cur.execute(f"SELECT * FROM {masktest_tables.COMPANY_NODES} ORDER BY 1, 2")
        corporations = [tuple(row) for row in cur.fetchall()]
        with pytest.raises(ValueError, match="need Splink"):
            masktest_tables.graph(
                cur, masktest_tables.WATCHLINE_EDGES, add_company_edges=True
            )
        with pytest.raises(ValueError, match="table for the corporations"):
            masktest_tables.graph(
                cur,
                masktest_tables.WATCHLINE_EDGES,
                add_splink_edges=True,
                add_company_edges=True,
            )
        conn.rollback()

    assert list(graph.edges(data=True)) == [
        (1, 2, {"type": "company", "weight": splink_edges.COMPANY_WEIGHT})
    ]
    assert corporations == [("SHARED CORP", 1), ("SHARED CORP", 2)]
