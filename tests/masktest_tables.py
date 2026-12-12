"""Scratch tables for the graph tests, which callers must roll back."""
from build_local_tables import sql_file, table_names
from portfoliograph.edges import populate_edges_table
from portfoliograph.graph import build_connections_table, build_graph

LANDLORDS = "wow_landlords_masktest"
CONNECTIONS = "landlords_with_connections_masktest"
EDGES = "wow_edges_masktest"
WATCHLINE_EDGES = "watchline_edges_masktest"
CURATED_NODES = "watchline_curated_nodes_masktest"
DEED_NODES = "watchline_deed_nodes_masktest"
COMPANY_NODES = "watchline_company_nodes_masktest"


def create_landlords(cur, landlords):
    """Fill a scratch landlords table from (name, house and street, apt, zip) rows.

    Each row gets its own building, numbered by its position in `landlords`.
    """
    names = table_names("_masktest")
    cur.execute(sql_file("create_landlords_table.sql", names))
    for i, (name, housestreet, apt, zipcode) in enumerate(landlords):
        bizaddr = " ".join(filter(None, [housestreet, apt])) + ", NEW YORK NY"
        cur.execute(
            f"""INSERT INTO {LANDLORDS}
                (bbl, registrationid, name, bizaddr, bizhousestreet, bizapt, bizzip)
                VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (f"{i:010}", i, name, bizaddr, housestreet, apt, zipcode),
        )


def create_connections(cur, landlords):
    create_landlords(cur, landlords)
    build_connections_table(
        cur, landlords_table=LANDLORDS, connections_table=CONNECTIONS
    )


def graph(cur, table, **kwargs):
    """Build the edges `table` from the scratch connections, and load its graph."""
    populate_edges_table(cur.connection, table, CONNECTIONS, **kwargs)
    return build_graph(cur, edges_table=table, connections_table=CONNECTIONS)
