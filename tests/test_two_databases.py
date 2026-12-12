"""The source database is only read, and what's built goes to the other one."""
import sys
from types import SimpleNamespace

import psycopg2
import pytest
from psycopg2.extras import DictCursor

import portfoliograph
from portfoliograph.graph import build_connections_table, copy_landlords
from tests import masktest_tables
from tests.nycdb_context import TEST_DB

SOURCE = "wow_landlords_source"
ROWS = [
    ("PAT DOE", "26 DELAVAN STREET", "", "11231"),
    ("PAT DOE", "26 DELAVAN STREET", "1", "11231"),
    ("PATRICK DOE", "99 OTHER AVENUE", "", "10001"),
]


def fill_source(cur):
    """A scratch source table, visible only to the connection that made it."""
    cur.execute(
        f"""
        CREATE TEMPORARY TABLE {SOURCE} (
            bbl char(10), registrationid int, name text, bizaddr text,
            bizhousestreet text, bizapt text, bizzip text
        )
        """
    )
    for i, (name, housestreet, apt, zipcode) in enumerate(ROWS):
        bizaddr = " ".join(filter(None, [housestreet, apt])) + ", NEW YORK NY"
        cur.execute(
            f"INSERT INTO {SOURCE} VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (f"{i:010}", i, name, bizaddr, housestreet, apt, zipcode),
        )


def test_landlords_are_copied_between_connections(db):
    kwargs = TEST_DB.psycopg2_connect_kwargs()
    source = psycopg2.connect(**kwargs)
    target = psycopg2.connect(**kwargs)
    try:
        fill_source(source.cursor())
        source.commit()
        source.set_session(readonly=True)
        cur = target.cursor(cursor_factory=DictCursor)
        copy_landlords(source, cur, SOURCE)
        # The source's table doesn't exist on the target connection.
        with pytest.raises(psycopg2.errors.UndefinedTable):
            cur.execute(f"SELECT * FROM {SOURCE}")
        target.rollback()

        copy_landlords(source, cur, SOURCE)
        build_connections_table(
            cur,
            landlords_table="wow_landlords",
            connections_table=masktest_tables.CONNECTIONS,
        )
        cur.execute(
            f"SELECT nodeid, name, bbls FROM {masktest_tables.CONNECTIONS} "
            "ORDER BY nodeid"
        )
        nodes = [tuple(row) for row in cur.fetchall()]
    finally:
        source.rollback()
        source.close()
        target.rollback()
        target.close()
    # Ordered by name then address, so the row with an apt comes first.
    assert nodes == [
        (1, "PAT DOE", ["0000000001"]),
        (2, "PAT DOE", ["0000000000"]),
        (3, "PATRICK DOE", ["0000000002"]),
    ]


def test_invalid_source_table_is_rejected():
    with pytest.raises(ValueError):
        copy_landlords(None, None, "wow_landlords; DROP TABLE x")


class FakeConn:
    def __init__(self):
        self.cursors = 0

    def cursor(self, *args, **kwargs):
        self.cursors += 1
        return FakeCursor()


class FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_deed_and_splink_edges_read_from_the_source_connection(db, monkeypatch):
    used = []

    def fake_deed_node_groups(cursor, contacts):
        used.append(("deed", cursor))
        return {}

    def fake_owner_edges(contacts, conn, **kwargs):
        used.append(("splink", conn))
        return SimpleNamespace(splink=[], company=[], corporations=[])

    # Stands in for portfoliograph.splink_edges, which needs the nlr package.
    fake_splink = SimpleNamespace(owner_edges=fake_owner_edges)
    monkeypatch.setattr("portfoliograph.edges.deed_node_groups", fake_deed_node_groups)
    monkeypatch.setitem(sys.modules, "portfoliograph.splink_edges", fake_splink)
    monkeypatch.setattr(portfoliograph, "splink_edges", fake_splink, raising=False)
    source = FakeConn()
    with db.connect() as conn:
        cur = conn.cursor(cursor_factory=DictCursor)
        masktest_tables.create_connections(cur, ROWS)
        masktest_tables.populate_edges_table(
            conn,
            masktest_tables.WATCHLINE_EDGES,
            masktest_tables.CONNECTIONS,
            add_deed_edges=True,
            deed_nodes_table=masktest_tables.DEED_NODES,
            add_splink_edges=True,
            source_conn=source,
        )
        conn.rollback()
    assert [name for name, _ in used] == ["deed", "splink"]
    assert used[1][1] is source
    assert isinstance(used[0][1], FakeCursor)
