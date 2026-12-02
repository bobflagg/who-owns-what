from pathlib import Path
from typing import Iterable, Iterator, List, Set, NamedTuple, TextIO
from psycopg2.extras import DictCursor, Json
import json
import itertools
import networkx as nx

from . import graph
from .table_names import rename_tables


SQL_DIR = Path(__file__).parent.resolve() / "sql"


class PortfolioRow(NamedTuple):
    orig_id: int
    bbls: List[str]
    landlord_names: List[str]
    graph: nx.Graph

    def to_json(self):
        return {
            "orig_id": self.orig_id,
            "bbls": self.bbls,
            "landlord_names": self.landlord_names,
            "portfolio": graph.to_json_graph(self.graph),
        }


def iter_portfolio_rows(
    conn,
    add_splink_edges: bool = True,
    landlords_table: str = "wow_landlords",
    connections_table: str = "landlords_with_connections",
) -> Iterable[PortfolioRow]:
    cur = conn.cursor(cursor_factory=DictCursor)

    g = graph.build_graph(
        cur,
        add_splink_edges=add_splink_edges,
        landlords_table=landlords_table,
        connections_table=connections_table,
    )

    # For each "connected component" (starting portfolio) we check if it's above
    # our "big" size (300 bbls currently) and then attempt to split it using
    # louvain_communities making use of our edge weights (quality of match based
    # on name and address matches), and continue this process until the
    # portfolio is either below 300 or there are no more splits possible using
    # this method. Then for the resulting final portfolios we create a row to be
    # added to the database table
    for id, portfolio_graph in graph.iter_split_graph(g):
        bbls: Set[str] = set()
        names: List[str] = []
        for node in portfolio_graph.nodes(data=True):
            bbls = bbls.union(node[1]["bbls"])
            names.append(node[1]["name"])
        yield PortfolioRow(
            orig_id=id,
            bbls=list(bbls),
            landlord_names=names,
            graph=portfolio_graph,
        )


def export_portfolios_table_json(conn, outfile: TextIO):
    outfile.write("[\n")
    components_written = 0

    for pr in iter_portfolio_rows(conn):
        if components_written > 0:
            outfile.write(",\n")
        outfile.write(json.dumps(pr.to_json()))
        components_written += 1

    outfile.write("]\n")


def grouper(n: int, iterable: Iterable[PortfolioRow]) -> Iterator[List[PortfolioRow]]:
    # https://stackoverflow.com/a/8991553

    it = iter(iterable)
    while True:
        chunk = list(itertools.islice(it, n))
        if not chunk:
            return
        yield chunk


def populate_portfolios_table(
    conn,
    batch_size=5000,
    table="wow_portfolios",
    add_splink_edges: bool = True,
    landlords_table: str = "wow_landlords",
    connections_table: str = "landlords_with_connections",
):
    with conn.cursor() as cursor:
        rows = iter_portfolio_rows(
            conn,
            add_splink_edges=add_splink_edges,
            landlords_table=landlords_table,
            connections_table=connections_table,
        )
        for chunk in grouper(batch_size, rows):
            # https://stackoverflow.com/a/10147451
            # why does it take so much work to put stuff in a table quickly
            args_str = b",".join(
                cursor.mogrify(
                    "(%s,%s,%s,%s)",
                    (
                        row.orig_id,
                        row.bbls,
                        row.landlord_names,
                        Json(graph.to_json_graph(row.graph)),
                    ),
                )
                for row in chunk
            ).decode()
            cursor.execute(
                f"""
                INSERT INTO {table} (orig_id, bbls, landlord_names, graph)
                VALUES {args_str}"""
            )

        update_sql = (SQL_DIR / "update_related_portfolios.sql").read_text()
        cursor.execute(rename_tables(update_sql, {"wow_portfolios": table}))
