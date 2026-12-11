import sys
from datetime import date

import pytest
from psycopg2.extras import DictCursor

from build_local_tables import main
from portfoliograph.deed_edges import (
    DEED_HUB_CAP,
    DEED_WEIGHT,
    LatestDeed,
    co_owned_lots,
    deed_nodes,
    fold_name,
    is_nominal,
)
from portfoliograph.graph import ConnectedLandlordRow
from tests import masktest_tables


def contact(nodeid, bbls):
    return ConnectedLandlordRow(nodeid, "NAME", "1 MAIN STREET", list(bbls))


def test_names_are_folded():
    assert fold_name("A.B.C. Realty, L.L.C.") == "ABCREALTYLLC"
    assert fold_name(None) == ""


@pytest.mark.parametrize(
    "amount, nominal", [(0, True), (100, True), (101, False), (None, False)]
)
def test_nominal_amounts(amount, nominal):
    assert is_nominal(amount) is nominal


def test_lots_held_or_restructured_are_co_owned():
    def deed(doc="new", grantors=("BUYER",), grantee="SHELL", amount=0):
        return LatestDeed(doc, set(grantors), grantee, amount)

    latest = {
        "held": deed(doc="joint"),
        "restructured": deed(),
        "sold_by_someone_else": deed(grantors=["OTHER"]),
        "sold_to_an_owner": deed(grantee="BIG"),
        "unknown_successor": deed(grantee="UNKNOWN"),
        "sold_for_money": deed(amount=1_000_000),
    }
    kept = co_owned_lots(
        "joint",
        [*latest, "no_deed"],
        {"BUYER"},
        latest,
        {"SHELL": 3, "BIG": 4},
    )
    assert kept == ["held", "restructured"]


def test_deeds_map_to_the_nodes_of_their_lots():
    contacts = [contact(1, ["a", "b"]), contact(2, ["c"]), contact(3, ["d"])]
    deeds = {"two": {"a", "c"}, "one_node": {"a", "b"}, "unmapped": {"d", "z"}}
    assert deed_nodes(deeds, contacts) == {"two": [1, 2]}


def test_hubs_are_removed():
    contacts = [contact(0, ["hub"])] + [
        contact(i, [f"lot{i}"]) for i in range(1, DEED_HUB_CAP + 3)
    ]
    deeds = {f"d{i}": {"hub", f"lot{i}"} for i in range(1, DEED_HUB_CAP + 2)}
    deeds["three"] = {"hub", "lot1", "lot2"}
    assert deed_nodes(deeds, contacts) == {"three": [1, 2]}
    del deeds["three"], deeds[f"d{DEED_HUB_CAP + 1}"]
    assert len(deed_nodes(deeds, contacts)) == DEED_HUB_CAP


@pytest.mark.parametrize("step", ["bldgs", "landlords"])
def test_no_deed_is_rejected_for_other_steps(step, monkeypatch, capsys):
    argv = ["x", step, "--suffix", "_x", "--no-deed"]
    monkeypatch.setattr(sys, "argv", argv + ["--database-url", "postgres://unused"])
    with pytest.raises(SystemExit):
        main()
    assert "only for these steps" in capsys.readouterr().err


# Temporary tables, which hide any real ones of the same names until rollback.
SOURCE_TABLES = """
    CREATE TEMPORARY TABLE real_property_master (
        documentid text, doctype text, docdate date, recordedfiled date, docamount bigint
    );
    CREATE TEMPORARY TABLE real_property_legals (documentid text, bbl char(10));
    CREATE TEMPORARY TABLE real_property_parties (
        documentid text, partytype smallint, name text
    );
    CREATE TEMPORARY TABLE pluto_latest (bbl char(10), bldgclass text);
    CREATE TEMPORARY TABLE hpd_contacts (
        registrationid int, type text, contactdescription text
    );
    CREATE TEMPORARY TABLE hpd_registrations_grouped_by_bbl_with_contacts (
        bbl char(10), registrationid int
    );
"""


def lot(i):
    return f"{i:010}"


def add_deed(cur, doc, lots, grantors, grantees, day, amount=500_000, kind="DEED"):
    cur.execute(
        "INSERT INTO real_property_master VALUES (%s, %s, %s, %s, %s)",
        (doc, kind, day, day, amount),
    )
    for i in lots:
        cur.execute("INSERT INTO real_property_legals VALUES (%s, %s)", (doc, lot(i)))
    for partytype, names in [(1, grantors), (2, grantees)]:
        for name in names:
            cur.execute(
                "INSERT INTO real_property_parties VALUES (%s, %s, %s)",
                (doc, partytype, name),
            )


# One landlord per lot, with no name or address in common.
ROWS = [(f"PERSON {i}", f"{i} STREET {i}", "", f"{10000 + i}") for i in range(14)]


def build(cur, **kwargs):
    return masktest_tables.graph(
        cur,
        masktest_tables.WATCHLINE_EDGES,
        add_deed_edges=True,
        deed_nodes_table=masktest_tables.DEED_NODES,
        **kwargs,
    )


def test_deeds_link_landlords(db):
    old, joint, later = date(2001, 1, 1), date(2015, 1, 1), date(2019, 1, 1)
    with db.connect() as conn:
        cur = conn.cursor(cursor_factory=DictCursor)
        cur.execute(SOURCE_TABLES)
        masktest_tables.create_connections(cur, ROWS)

        # Held since one deed, even an old one. A mortgage afterwards is ignored.
        add_deed(cur, "held", [0, 1], ["SELLER"], ["HOLDER LLC"], old)
        add_deed(cur, "mortgage", [0], [], ["LENDER"], later, kind="MTGE")
        # One lot sold on, so the deed no longer links anything.
        add_deed(cur, "resold", [2, 3], ["SELLER"], ["FLIPPER LLC"], old)
        add_deed(cur, "resale", [3], ["FLIPPER LLC"], ["NEWCOMER LLC"], later)
        # Each lot moved into its own company for nothing.
        add_deed(cur, "bought", [4, 5], ["SELLER"], ["PARENT LLC"], joint)
        add_deed(cur, "move4", [4], ["Parent, L.L.C."], ["FOUR LLC"], later, 0)
        add_deed(cur, "move5", [5], ["PARENT LLC"], ["FIVE LLC"], later, 0)
        # The same, but at market prices.
        add_deed(cur, "bought2", [6, 7], ["SELLER"], ["OTHER LLC"], joint)
        add_deed(cur, "sale6", [6], ["OTHER LLC"], ["SIX LLC"], later)
        add_deed(cur, "sale7", [7], ["OTHER LLC"], ["SEVEN LLC"], later)
        # An institution on either side.
        add_deed(cur, "public", [8, 9], ["CITY OF NEW YORK"], ["TWO PEOPLE"], joint)
        # Mostly condo and co-op lots.
        add_deed(cur, "coop", [10, 11], ["SELLER"], ["SHAREHOLDERS"], joint)
        cur.execute("INSERT INTO pluto_latest VALUES (%s, 'R4')", (lot(10),))
        cur.execute(
            "INSERT INTO hpd_registrations_grouped_by_bbl_with_contacts "
            "VALUES (%s, 1)",
            (lot(11),),
        )
        cur.execute("INSERT INTO hpd_contacts VALUES (1, 'HeadOfficer', 'CO-OP')")
        # After the date of the build.
        add_deed(cur, "future", [12, 13], ["SELLER"], ["LATER LLC"], date(2999, 1, 1))

        wow = masktest_tables.graph(cur, masktest_tables.EDGES)
        watchline = build(cur)
        cur.execute(f"SELECT * FROM {masktest_tables.DEED_NODES} ORDER BY 1, 2")
        nodes = [tuple(row) for row in cur.fetchall()]
        cur.execute(
            f"SELECT nodeid, bbls[1] FROM {masktest_tables.CONNECTIONS}",
        )
        lot_of = {nodeid: int(bbl) for nodeid, bbl in cur.fetchall()}
        conn.rollback()

    assert list(wow.edges) == []
    assert sorted(sorted([lot_of[a], lot_of[b]]) for a, b in watchline.edges) == [
        [0, 1],
        [4, 5],
    ]
    assert [data for _, _, data in watchline.edges(data=True)] == [
        {"type": "deed", "weight": DEED_WEIGHT}
    ] * 2
    assert sorted((doc, lot_of[nodeid]) for doc, nodeid in nodes) == [
        ("bought", 4),
        ("bought", 5),
        ("held", 0),
        ("held", 1),
    ]


def test_deed_outranks_a_name_edge(db):
    rows = [
        ("PAT DOE", "26 DELAVAN STREET", "1", "11231"),
        ("PAT DOE", "26 DELAVAN STREET", "", "11231"),
    ]
    with db.connect() as conn:
        cur = conn.cursor(cursor_factory=DictCursor)
        cur.execute(SOURCE_TABLES)
        masktest_tables.create_connections(cur, rows)
        add_deed(cur, "held", [0, 1], ["SELLER"], ["HOLDER LLC"], date(2001, 1, 1))
        g = build(cur)
        conn.rollback()
    assert list(g.edges(data="type")) == [(1, 2, "deed")]


def test_deed_edges_need_a_nodes_table():
    with pytest.raises(ValueError):
        masktest_tables.populate_edges_table(None, add_deed_edges=True)
