from pathlib import Path
from typing import FrozenSet, Optional

from psycopg2.extras import DictCursor, execute_values

from .curated import CURATED_WEIGHT, CuratedList, group_pairs, match_curated
from .deed_edges import DEED_WEIGHT, deed_node_groups
from .graph import load_contacts
from .table_names import rename_tables

SQL_DIR = Path(__file__).parent.resolve() / "sql"


def populate_edges_table(
    conn,
    table: str = "wow_edges",
    connections_table: str = "landlords_with_connections",
    *,
    mask_addresses: bool = False,
    add_splink_edges: bool = False,
    add_company_edges: bool = False,
    company_nodes_table: Optional[str] = None,
    company_blocklist: FrozenSet[str] = frozenset(),
    curated: Optional[CuratedList] = None,
    curated_nodes_table: Optional[str] = None,
    add_deed_edges: bool = False,
    deed_nodes_table: Optional[str] = None,
    source_conn=None,
):
    """(Re)create `table` from an existing connections table, which is only read.

    Everything is written to `conn`. The deed and Splink edges read NYCDB data from
    `source_conn`, which is only read and defaults to `conn`.

    `add_company_edges` needs `add_splink_edges`: both come from one Splink run.

    `curated_nodes_table`, `deed_nodes_table` and `company_nodes_table` are also recreated
    if given, and are required with `curated`, `add_deed_edges` and `add_company_edges`.
    """
    if add_company_edges and not add_splink_edges:
        raise ValueError("Company edges need Splink edges")
    if add_company_edges and company_nodes_table is None:
        raise ValueError("Company edges need a table for the corporations")
    if curated is not None and curated_nodes_table is None:
        raise ValueError("Curated edges need a table for the matched nodes")
    if add_deed_edges and deed_nodes_table is None:
        raise ValueError("Deed edges need a table for the linked nodes")
    if source_conn is None:
        source_conn = conn
    names = {"wow_edges": table, "landlords_with_connections": connections_table}
    with conn.cursor(cursor_factory=DictCursor) as cur:
        sql = (SQL_DIR / "create_edges_table.sql").read_text()
        cur.execute(rename_tables(sql, names), {"mask": mask_addresses})
        if curated_nodes_table is not None:
            sql = (SQL_DIR / "create_curated_nodes_table.sql").read_text()
            nodes_names = {"watchline_curated_nodes": curated_nodes_table}
            cur.execute(rename_tables(sql, nodes_names))
        if deed_nodes_table is not None:
            sql = (SQL_DIR / "create_deed_nodes_table.sql").read_text()
            deed_names = {"watchline_deed_nodes": deed_nodes_table}
            cur.execute(rename_tables(sql, deed_names))
        if company_nodes_table is not None:
            sql = (SQL_DIR / "create_company_nodes_table.sql").read_text()
            company_names = {"watchline_company_nodes": company_nodes_table}
            cur.execute(rename_tables(sql, company_names))
        if curated is None and not add_deed_edges and not add_splink_edges:
            return

        contacts = load_contacts(cur, connections_table)
        # Before Splink, so a bad entry fails without running the model.
        if curated is not None:
            _add_curated_edges(cur, table, curated_nodes_table, contacts, curated)
        if add_deed_edges:
            _add_deed_edges(cur, table, deed_nodes_table, contacts, source_conn)
        if not add_splink_edges:
            return

        from . import splink_edges

        # One resolution gives both edge types.
        found = splink_edges.owner_edges(
            contacts,
            source_conn,
            company=add_company_edges,
            blocked=company_blocklist,
        )
        _insert_edges(
            cur,
            table,
            [
                (a, b, "CONNECTED_BY_SPLINK", splink_edges.SPLINK_WEIGHT)
                for a, b in found.splink
            ]
            + [
                (a, b, "CONNECTED_BY_COMPANY", splink_edges.COMPANY_WEIGHT)
                for a, b in found.company
            ],
        )
        if add_company_edges:
            execute_values(
                cur,
                f"INSERT INTO {company_nodes_table} VALUES %s",
                found.corporations,
                page_size=5000,
            )


def _insert_edges(cur, table, rows):
    execute_values(cur, f"INSERT INTO {table} VALUES %s", rows, page_size=5000)


def _add_curated_edges(cur, table, nodes_table, contacts, curated: CuratedList):
    matches = match_curated(contacts, curated.entries)
    _insert_edges(
        cur,
        table,
        [
            (a, b, "CONNECTED_BY_CURATION", CURATED_WEIGHT)
            for a, b in group_pairs(matches)
        ],
    )
    execute_values(
        cur,
        f"INSERT INTO {nodes_table} VALUES %s",
        [
            (entry.id, entry.label, entry.evidence, nodeid, curated.source_file)
            for entry in curated.entries
            for nodeid in matches[entry.id]
        ],
        page_size=5000,
    )


def _add_deed_edges(cur, table, nodes_table, contacts, source_conn):
    with source_conn.cursor() as source_cur:
        groups = deed_node_groups(source_cur, contacts)
    _insert_edges(
        cur,
        table,
        [(a, b, "CONNECTED_BY_DEED", DEED_WEIGHT) for a, b in group_pairs(groups)],
    )
    execute_values(
        cur,
        f"INSERT INTO {nodes_table} VALUES %s",
        [(doc, nodeid) for doc, nodeids in groups.items() for nodeid in nodeids],
        page_size=5000,
    )
