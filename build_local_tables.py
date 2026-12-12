"""Build the portfolio tables in the Watchline database from the JustFix database.

Two databases are used, each named by an environment variable (a .env file is read
if python-dotenv is installed) or its option:

  JUSTFIX_DATABASE_URL    only read: wow_landlords, and the NYCDB tables (ACRIS,
                          PLUTO, HPD contacts) behind deed and Splink edges
  WATCHLINE_DATABASE_URL  everything built: landlords_with_connections, wow_edges,
                          wow_portfolios, watchline_edges, watchline_portfolios,
                          watchline_curated_nodes, watchline_deed_nodes,
                          watchline_company_nodes

They must be different databases. JustFix's own landlords_with_connections isn't
used: ours has is_masked and ordered nodeids.

The portfolios step copies wow_landlords into the Watchline database, builds
landlords_with_connections from it, then builds two sets from that table:

  wow_edges, wow_portfolios
      name and address matches, as in the original WoW
  watchline_edges, watchline_portfolios
      name matches, address matches except at shared offices
      (portfoliograph/data), Splink matches, and buildings conveyed on one ACRIS
      deed (portfoliograph/deed_edges.py)

--no-mask, --no-splink, --no-deed, --no-company and --curated change only the watchline
set. The deeds that link nodes go in watchline_deed_nodes.

Company edges join landlords that Splink resolved to different owners but that share a
corporate co-owner (nlr's feedback pass). They come from the same Splink run, so
--no-splink turns them off too. --no-company drops them without the Splink edges.
The corporations behind them go in watchline_company_nodes. Corporations listed in
portfoliograph/data/company_blocklist.csv (or --company-blocklist FILE) don't link
them; --no-company-blocklist lets every one.

--curated adds the hand-verified links in
portfoliograph/data/curated_connections.json, or in the file given. It is off
unless passed, so rebuilding without it removes them. The matched nodes go in
watchline_curated_nodes.

Tables get the standard names. To build alongside existing ones, pass --suffix
(for example _local), or name any table in full (--edges-table and so on).

Tables belong to whoever connects. To have another role own them, pass --role,
which needs membership of that role (or a superuser connection):

  portfolios --role wow

Every portfolios build drops and recreates the connections table. Other existing
outputs are only replaced with --replace.

Steps:

  portfolios  needs networkx and nyc-landlord-resolution, and for deed edges the
              NYCDB ACRIS and PLUTO datasets
  edges       the same; rebuilds both edges tables from the existing connections
              table. Run portfolios afterwards, or the portfolios won't match them.
"""

import argparse
import os
from pathlib import Path
from typing import Dict, List, Optional

import psycopg2
from psycopg2 import sql

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

from portfoliograph.company_blocklist import BLOCKLIST_PATH, load_blocklist
from portfoliograph.curated import CURATED_PATH, load_curated, report_splits
from portfoliograph.table_names import VALID_NAME, rename_tables

SQL_DIR = Path(__file__).parent.resolve() / "sql"

RENAMED = [
    "hpd_registrations_with_contacts",
    "hpd_registrations_with_contacts_temporary",
    "wow_bldgs",
    "wow_bldgs_temporary",
    "wow_landlords",
    "landlords_with_connections",
    "wow_portfolios",
    "wow_edges",
    "watchline_portfolios",
    "watchline_edges",
    "watchline_curated_nodes",
    "watchline_deed_nodes",
    "watchline_company_nodes",
]

OUTPUTS = {
    # landlords_with_connections is also written, but it's an intermediate derived
    # from wow_landlords, so every portfolios build regenerates it.
    "portfolios": [
        "wow_edges",
        "watchline_edges",
        "wow_portfolios",
        "watchline_portfolios",
        "watchline_curated_nodes",
        "watchline_deed_nodes",
        "watchline_company_nodes",
    ],
    "edges": [
        "wow_edges",
        "watchline_edges",
        "watchline_curated_nodes",
        "watchline_deed_nodes",
        "watchline_company_nodes",
    ],
}


def table_names(
    suffix: str = "",
    portfolios_suffix: Optional[str] = None,
    connections_table: Optional[str] = None,
    portfolios_table: Optional[str] = None,
    edges_table: Optional[str] = None,
    watchline_edges_table: Optional[str] = None,
    watchline_portfolios_table: Optional[str] = None,
    curated_nodes_table: Optional[str] = None,
    deed_nodes_table: Optional[str] = None,
    company_nodes_table: Optional[str] = None,
) -> Dict[str, str]:
    if portfolios_suffix is not None:
        if portfolios_table is not None or watchline_portfolios_table is not None:
            raise ValueError("Give a portfolios suffix or portfolios tables, not both")
    if connections_table is not None:
        # It's dropped without --replace, so don't let it name some other table.
        if not connections_table.startswith("landlords_with_connections"):
            raise ValueError(
                "The connections table must start with landlords_with_connections"
            )
    if portfolios_suffix is None:
        portfolios_suffix = suffix
    names = {name: name + suffix for name in RENAMED}
    for name in ["wow_portfolios", "watchline_portfolios"]:
        names[name] = name + portfolios_suffix
    if connections_table is not None:
        names["landlords_with_connections"] = connections_table
    if portfolios_table is not None:
        names["wow_portfolios"] = portfolios_table
    if edges_table is not None:
        names["wow_edges"] = edges_table
    if watchline_edges_table is not None:
        names["watchline_edges"] = watchline_edges_table
    if watchline_portfolios_table is not None:
        names["watchline_portfolios"] = watchline_portfolios_table
    if curated_nodes_table is not None:
        names["watchline_curated_nodes"] = curated_nodes_table
    if deed_nodes_table is not None:
        names["watchline_deed_nodes"] = deed_nodes_table
    if company_nodes_table is not None:
        names["watchline_company_nodes"] = company_nodes_table
    if len(set(names.values())) != len(names):
        raise ValueError("Each table needs its own name")
    for name in names.values():
        if not VALID_NAME.fullmatch(name):
            raise ValueError(f"Invalid table name: {name!r}")
    return names


def sql_file(filename: str, names: Dict[str, str]) -> str:
    return rename_tables((SQL_DIR / filename).read_text(), names)


def existing_tables(conn, tables: List[str]) -> List[str]:
    with conn.cursor() as cur:
        found = []
        for table in tables:
            cur.execute("SELECT to_regclass(%s)", (f"public.{table}",))
            if cur.fetchone()[0] is not None:
                found.append(table)
        return found


def set_role(conn, role: str):
    with conn.cursor() as cur:
        cur.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))


def build_portfolios(
    conn,
    source_conn,
    names,
    add_splink_edges,
    mask_addresses,
    curated=None,
    add_deed_edges=False,
    add_company_edges=False,
    company_blocklist=frozenset(),
):
    from portfoliograph.graph import build_connections_table, copy_landlords
    from portfoliograph.table import populate_portfolios_table

    with conn.cursor() as cur:
        # A temporary wow_landlords, which the connections SQL then reads.
        copy_landlords(source_conn, cur)
        build_connections_table(
            cur,
            landlords_table="wow_landlords",
            connections_table=names["landlords_with_connections"],
        )
    build_edges(
        conn,
        source_conn,
        names,
        add_splink_edges,
        mask_addresses,
        curated,
        add_deed_edges,
        add_company_edges,
        company_blocklist,
    )
    for edges, portfolios in [
        ("wow_edges", "wow_portfolios"),
        ("watchline_edges", "watchline_portfolios"),
    ]:
        with conn.cursor() as cur:
            table = {"wow_portfolios": names[portfolios]}
            cur.execute(sql_file("create_portfolios_table.sql", table))
        populate_portfolios_table(
            conn,
            table=names[portfolios],
            edges_table=names[edges],
            connections_table=names["landlords_with_connections"],
        )
    if curated is not None:
        with conn.cursor() as cur:
            report_splits(
                cur, names["watchline_curated_nodes"], names["watchline_portfolios"]
            )


def build_edges(
    conn,
    source_conn,
    names,
    add_splink_edges,
    mask_addresses,
    curated=None,
    add_deed_edges=False,
    add_company_edges=False,
    company_blocklist=frozenset(),
):
    from portfoliograph.edges import populate_edges_table

    connections_table = names["landlords_with_connections"]
    populate_edges_table(conn, names["wow_edges"], connections_table)
    populate_edges_table(
        conn,
        names["watchline_edges"],
        connections_table,
        mask_addresses=mask_addresses,
        add_splink_edges=add_splink_edges,
        add_company_edges=add_company_edges and add_splink_edges,
        curated=curated,
        curated_nodes_table=names["watchline_curated_nodes"],
        add_deed_edges=add_deed_edges,
        deed_nodes_table=names["watchline_deed_nodes"],
        company_nodes_table=names["watchline_company_nodes"],
        company_blocklist=company_blocklist,
        source_conn=source_conn,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=list(OUTPUTS))
    parser.add_argument(
        "--suffix", default="", help="add to every table name, e.g. _local"
    )
    parser.add_argument(
        "--portfolios-suffix", help="suffix for both portfolios tables, if different"
    )
    parser.add_argument(
        "--connections-table", help="full name for the connections table"
    )
    parser.add_argument("--portfolios-table", help="full name for wow_portfolios")
    parser.add_argument("--edges-table", help="full name for wow_edges")
    parser.add_argument("--watchline-edges-table", help="full name for watchline_edges")
    parser.add_argument(
        "--watchline-portfolios-table", help="full name for watchline_portfolios"
    )
    parser.add_argument(
        "--curated-nodes-table", help="full name for watchline_curated_nodes"
    )
    parser.add_argument("--deed-nodes-table", help="full name for watchline_deed_nodes")
    parser.add_argument(
        "--company-nodes-table", help="full name for watchline_company_nodes"
    )
    parser.add_argument(
        "--justfix-database-url",
        default=os.environ.get("JUSTFIX_DATABASE_URL"),
        help="read-only source (default: JUSTFIX_DATABASE_URL)",
    )
    parser.add_argument(
        "--watchline-database-url",
        default=os.environ.get("WATCHLINE_DATABASE_URL"),
        help="where tables are built (default: WATCHLINE_DATABASE_URL)",
    )
    parser.add_argument("--role", help="build as this role, so it owns the tables")
    parser.add_argument(
        "--replace", action="store_true", help="rebuild tables that already exist"
    )
    parser.add_argument(
        "--no-splink", action="store_true", help="no Splink edges on the watchline side"
    )
    parser.add_argument(
        "--no-deed", action="store_true", help="no deed edges on the watchline side"
    )
    parser.add_argument(
        "--no-company",
        action="store_true",
        help="no company edges on the watchline side (they also need Splink)",
    )
    parser.add_argument(
        "--company-blocklist",
        default=str(BLOCKLIST_PATH),
        metavar="FILE",
        help="corporations that don't link company edges (default: the shipped file)",
    )
    parser.add_argument(
        "--no-company-blocklist",
        action="store_true",
        help="let every shared corporation link company edges",
    )
    parser.add_argument(
        "--no-mask",
        action="store_true",
        help="let shared office addresses link landlords on the watchline side",
    )
    parser.add_argument(
        "--curated",
        nargs="?",
        const=str(CURATED_PATH),
        metavar="FILE",
        help="add curated links on the watchline side (default FILE: the shipped one)",
    )
    args = parser.parse_args()

    if not args.watchline_database_url:
        parser.error("set WATCHLINE_DATABASE_URL or pass --watchline-database-url")
    # The edges step reads only the connections table, unless deeds or Splink need
    # the NYCDB tables.
    needs_justfix = args.step == "portfolios" or not (args.no_splink and args.no_deed)
    if needs_justfix and not args.justfix_database_url:
        parser.error("set JUSTFIX_DATABASE_URL or pass --justfix-database-url")
    if args.justfix_database_url == args.watchline_database_url:
        parser.error("the JustFix and Watchline databases must be different")
    for option, steps in [
        ("connections_table", ["portfolios", "edges"]),
        ("portfolios_table", ["portfolios"]),
        ("watchline_portfolios_table", ["portfolios"]),
        ("edges_table", ["portfolios", "edges"]),
        ("watchline_edges_table", ["portfolios", "edges"]),
        ("curated_nodes_table", ["portfolios", "edges"]),
        ("deed_nodes_table", ["portfolios", "edges"]),
        ("company_nodes_table", ["portfolios", "edges"]),
        ("curated", ["portfolios", "edges"]),
    ]:
        if getattr(args, option) is not None and args.step not in steps:
            flag = "--" + option.replace("_", "-")
            parser.error(f"{flag} is only for these steps: {', '.join(steps)}")
    try:
        names = table_names(
            args.suffix,
            portfolios_suffix=args.portfolios_suffix,
            connections_table=args.connections_table,
            portfolios_table=args.portfolios_table,
            edges_table=args.edges_table,
            watchline_edges_table=args.watchline_edges_table,
            watchline_portfolios_table=args.watchline_portfolios_table,
            curated_nodes_table=args.curated_nodes_table,
            deed_nodes_table=args.deed_nodes_table,
            company_nodes_table=args.company_nodes_table,
        )
        # Read before connecting, so a bad file fails right away.
        curated = None if args.curated is None else load_curated(args.curated)
        blocklist = (
            frozenset()
            if args.no_company_blocklist
            else load_blocklist(args.company_blocklist)
        )
    except (OSError, ValueError) as e:
        parser.error(str(e))
    outputs = [names[name] for name in OUTPUTS[args.step]]

    # Connect to JustFix first, as read-only, so nothing can be written to it.
    source_conn = None
    if needs_justfix:
        source_conn = psycopg2.connect(args.justfix_database_url)
        source_conn.set_session(readonly=True)
    try:
        conn = psycopg2.connect(args.watchline_database_url)
        try:
            # One transaction per step, so a failure leaves nothing half built.
            with conn:
                if args.role is not None:
                    set_role(conn, args.role)
                found = existing_tables(conn, outputs)
                if found and not args.replace:
                    parser.error(f"already exists: {', '.join(found)} (see --replace)")
                if args.step == "portfolios":
                    build_portfolios(
                        conn,
                        source_conn,
                        names,
                        not args.no_splink,
                        not args.no_mask,
                        curated,
                        not args.no_deed,
                        not args.no_company,
                        blocklist,
                    )
                else:
                    build_edges(
                        conn,
                        source_conn,
                        names,
                        not args.no_splink,
                        not args.no_mask,
                        curated,
                        not args.no_deed,
                        not args.no_company,
                        blocklist,
                    )
        finally:
            conn.close()
    finally:
        if source_conn is not None:
            source_conn.rollback()
            source_conn.close()
    print(f"Built {', '.join(outputs)}.")


if __name__ == "__main__":
    # Not in main(), so tests never read a real .env.
    if load_dotenv is not None:
        load_dotenv()
    main()
