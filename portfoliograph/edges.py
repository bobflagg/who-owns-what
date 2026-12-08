from pathlib import Path

import networkx as nx
from psycopg2.extras import DictCursor, execute_values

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
):
    """(Re)create `table` from an existing connections table, which is only read."""
    names = {"wow_edges": table, "landlords_with_connections": connections_table}
    with conn.cursor(cursor_factory=DictCursor) as cur:
        sql = (SQL_DIR / "create_edges_table.sql").read_text()
        cur.execute(rename_tables(sql, names), {"mask": mask_addresses})
        if not add_splink_edges:
            return

        from . import splink_edges

        contacts = load_contacts(cur, connections_table)
        # With no other edges in the graph, every same-owner pair gets one.
        g = nx.Graph()
        g.add_nodes_from(contact.nodeid for contact in contacts)
        splink_edges.add_to_graph(g, contacts, conn)
        execute_values(
            cur,
            f"INSERT INTO {table} VALUES %s",
            [
                (min(a, b), max(a, b), "CONNECTED_BY_SPLINK", weight)
                for a, b, weight in g.edges(data="weight")
            ],
            page_size=5000,
        )
