from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import Any, Dict, Callable, Iterator, List, NamedTuple
from collections import Counter
import networkx as nx

from .masked_addresses import load_masked_addresses
from .table_names import VALID_NAME, rename_tables


SQL_DIR = Path(__file__).parent.resolve() / "sql"


# Lowest priority last: a pair with several types of edge uses the first one.
EDGE_TYPES = {
    "CONNECTED_BY_CURATION": "curated",
    "CONNECTED_BY_DEED": "deed",
    "CONNECTED_BY_COMPANY": "company",
    "CONNECTED_BY_NAME": "name",
    "CONNECTED_BY_ADDRESS": "bizaddr",
    "CONNECTED_BY_SPLINK": "splink",
}


class ConnectedLandlordRow(NamedTuple):
    nodeid: int
    name: str
    bizaddr: str
    bbls: List[str]


LANDLORD_COLUMNS = ["bbl", "name", "bizaddr", "bizhousestreet", "bizapt", "bizzip"]


def copy_landlords(source_conn, cursor, source_table: str = "wow_landlords"):
    """Copy the landlords the connections SQL reads into a temporary `wow_landlords`.

    `source_conn` is only read. The temporary table is on `cursor`'s connection and
    shadows any real table of that name there, so landlords_with_connections.sql
    can be run unchanged against it. It's dropped when that session ends.
    """
    if not VALID_NAME.fullmatch(source_table):
        raise ValueError(f"Invalid table name: {source_table!r}")
    columns = ", ".join(LANDLORD_COLUMNS)
    print(f"Copying {source_table}")
    cursor.execute(
        """
        DROP TABLE IF EXISTS pg_temp.wow_landlords;
        CREATE TEMPORARY TABLE wow_landlords (
            bbl char(10),
            name text,
            bizaddr text,
            bizhousestreet text,
            bizapt text,
            bizzip text
        );
        """
    )
    # Spooled to disk past 256 MiB, so a large table doesn't have to fit in memory.
    with SpooledTemporaryFile(max_size=2**28) as f:
        with source_conn.cursor() as source_cur:
            source_cur.copy_expert(
                f"COPY (SELECT {columns} FROM {source_table}) TO STDOUT", f
            )
        f.seek(0)
        cursor.copy_expert(f"COPY wow_landlords ({columns}) FROM STDIN", f)


def build_connections_table(
    cursor,
    landlords_table: str = "wow_landlords",
    connections_table: str = "landlords_with_connections",
):
    """(Re)create `connections_table`: the graph's nodes and their matches."""
    print("Making landlord connections")
    sql = (SQL_DIR / "landlords_with_connections.sql").read_text()
    sql = rename_tables(
        sql,
        {
            "wow_landlords": landlords_table,
            "landlords_with_connections": connections_table,
        },
    )
    load_masked_addresses(cursor)
    cursor.execute(sql)


def load_contacts(
    dict_cursor, connections_table: str = "landlords_with_connections"
) -> List[ConnectedLandlordRow]:
    sql = """
        SELECT nodeid, name, bizaddr, bbls FROM landlords_with_connections
        ORDER BY nodeid
    """
    names = {"landlords_with_connections": connections_table}
    dict_cursor.execute(rename_tables(sql, names))
    return [ConnectedLandlordRow(**row) for row in dict_cursor.fetchall()]


def build_graph(
    dict_cursor,
    edges_table: str = "wow_edges",
    connections_table: str = "landlords_with_connections",
) -> nx.Graph:
    """Load the graph from existing connections and edges tables."""
    g = nx.Graph()

    print(f"Building graph from {edges_table}")
    for contact in load_contacts(dict_cursor, connections_table):
        g.add_node(
            contact.nodeid,
            name=contact.name,
            bizAddr=contact.bizaddr,
            bbls=contact.bbls,
        )

    sql = """
        SELECT DISTINCT ON (source_nodeid, target_nodeid)
            source_nodeid, target_nodeid, edge_type, weight::float8
        FROM wow_edges
        ORDER BY source_nodeid, target_nodeid, array_position(%s, edge_type)
    """
    dict_cursor.execute(
        rename_tables(sql, {"wow_edges": edges_table}), (list(EDGE_TYPES),)
    )
    for source, target, edge_type, weight in dict_cursor.fetchall():
        g.add_edge(source, target, type=EDGE_TYPES[edge_type], weight=weight)

    return g


def portfolio_size(portfolio_subgraph):
    n_bbls = sum([len(node[1]["bbls"]) for node in portfolio_subgraph.nodes(data=True)])
    return n_bbls


def portfolio_is_too_big(portfolio_subgraph: Any) -> bool:
    MAX_SIZE = 300
    n_bbls = portfolio_size(portfolio_subgraph)
    return n_bbls > MAX_SIZE


def split_subgraph_if(
    graph: nx.Graph, subgraph: Any, predicate: Callable[[Any], bool], id: int
):
    RESOLUTION = 0.1
    if predicate(subgraph):
        for comm in nx.community.louvain_communities(
            subgraph, resolution=RESOLUTION, weight="weight"
        ):
            comm_subgraph = graph.subgraph(comm)
            if portfolio_size(comm_subgraph) == portfolio_size(subgraph):
                yield (id, comm_subgraph)
            else:
                yield from split_subgraph_if(graph, comm_subgraph, predicate, id)
    else:
        yield (id, subgraph)


def iter_split_graph(graph: nx.Graph) -> Iterator[Any]:
    print("Finding and splitting portfolios")
    for id, cc in enumerate(nx.connected_components(graph), 1):
        portfolio_subgraph = graph.subgraph(cc)
        yield from split_subgraph_if(
            graph, portfolio_subgraph, portfolio_is_too_big, id
        )


def to_json_graph(graph: nx.Graph) -> Dict[str, Any]:
    """
    Output a portfolio's graph as JSON based on this schema:

    https://github.com/JustFixNYC/hpd-graph-fun/blob/main/typescript/portfolio.d.ts
    """

    ret_nodes: List[Dict[str, Any]] = []
    ret_edges: List[Dict[str, Any]] = []

    raw_nodes = [n for n in graph.nodes(data=True)]

    # Identify common names/addresses for "compound"/group nodes in viz
    all_names = [n[1]["name"] for n in raw_nodes]
    all_bizaddrs = [n[1]["bizAddr"] for n in raw_nodes]
    parent_names = [x for x, n in Counter(all_names).most_common() if n > 4]
    parent_bizaddrs = [x for x, n in Counter(all_bizaddrs).most_common() if n > 4]
    name_nodes = [{"id": name, "type": "name"} for name in parent_names]
    bizaddr_nodes = [{"id": bizaddr, "type": "bizAddr"} for bizaddr in parent_bizaddrs]

    ret_nodes.extend(name_nodes + bizaddr_nodes)

    for id, attrs in raw_nodes:
        node_values = {
            "id": id,
            "type": "owner",
            "name": attrs["name"],
            "bizAddr": attrs["bizAddr"],
            "bbls": attrs["bbls"],
        }

        # Can only have one parent, so prioritize bizaddr
        if attrs["bizAddr"] in parent_bizaddrs:
            node_values.update({"parent": attrs["bizAddr"]})
        elif attrs["name"] in parent_names:
            node_values.update({"parent": attrs["name"]})

        ret_nodes.append(node_values)

    for _from, to, attrs in graph.edges(data=True):
        ret_edges.append(
            {
                "source": _from,
                "target": to,
                "type": attrs["type"],
                "weight": attrs["weight"],
            }
        )
    return {
        "nodes": ret_nodes,
        "edges": ret_edges,
    }
