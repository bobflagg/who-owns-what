"""Build the portfolio tables under suffixed names in an existing NYCDB database.

For example, `--suffix _local` creates wow_bldgs_local, wow_landlords_local,
landlords_with_connections_local and so on (plus
hpd_registrations_with_contacts_local, which wow_bldgs is built from).

Any table can instead be named in full. For example, to build the standard
names from an existing wow_landlords, which is only read:

  bldgs --suffix _local --bldgs-table wow_bldgs
  portfolios --suffix _local --landlords-table wow_landlords
      --connections-table landlords_with_connections
      --edges-table wow_edges --watchline-edges-table watchline_edges
      --portfolios-table wow_portfolios
      --watchline-portfolios-table watchline_portfolios
      --curated-nodes-table watchline_curated_nodes
      --deed-nodes-table watchline_deed_nodes

The portfolios step builds two sets from one connections table:

  wow_edges, wow_portfolios
      name and address matches, as in the original WoW
  watchline_edges, watchline_portfolios
      name matches, address matches except at shared offices
      (portfoliograph/data), Splink matches, and buildings conveyed on one ACRIS
      deed (portfoliograph/deed_edges.py)

--no-mask, --no-splink, --no-deed and --curated change only the watchline set.
The deeds that link nodes go in watchline_deed_nodes.

--curated adds the hand-verified links in
portfoliograph/data/curated_connections.json, or in the file given. It is off
unless passed, so rebuilding without it removes them. The matched nodes go in
watchline_curated_nodes.

Tables belong to whoever connects. To have another role own them, pass --role,
which needs membership of that role (or a superuser connection):

  portfolios --suffix _local --role wow ...

Every portfolios build drops and recreates the connections table. Other existing
outputs are only replaced with --replace.

Steps, in order:

  bldgs       needs psycopg2 and the NYCDB datasets used by create_bldgs_table.sql
  landlords   needs Geosupport (see Dockerfile.landlords)
  portfolios  needs networkx and nyc-landlord-resolution, and for deed edges the
              NYCDB ACRIS and PLUTO datasets
  edges       the same; rebuilds both edges tables from an existing connections
              table. Run portfolios afterwards, or the portfolios won't match them.
"""
import argparse
import os
from pathlib import Path
from typing import Dict, List, Optional

import psycopg2
from psycopg2 import sql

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
]

OUTPUTS = {
    "bldgs": ["hpd_registrations_with_contacts", "wow_bldgs"],
    "landlords": ["wow_landlords"],
    # landlords_with_connections is also written, but it's an intermediate derived
    # from wow_landlords, so every portfolios build regenerates it.
    "portfolios": [
        "wow_edges",
        "watchline_edges",
        "wow_portfolios",
        "watchline_portfolios",
        "watchline_curated_nodes",
        "watchline_deed_nodes",
    ],
    "edges": [
        "wow_edges",
        "watchline_edges",
        "watchline_curated_nodes",
        "watchline_deed_nodes",
    ],
}


def table_names(
    suffix: str,
    portfolios_suffix: Optional[str] = None,
    landlords_table: Optional[str] = None,
    bldgs_table: Optional[str] = None,
    connections_table: Optional[str] = None,
    portfolios_table: Optional[str] = None,
    edges_table: Optional[str] = None,
    watchline_edges_table: Optional[str] = None,
    watchline_portfolios_table: Optional[str] = None,
    curated_nodes_table: Optional[str] = None,
    deed_nodes_table: Optional[str] = None,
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
    if not suffix or not portfolios_suffix:
        raise ValueError("A suffix is required, so existing tables are left alone")
    names = {name: name + suffix for name in RENAMED}
    for name in ["wow_portfolios", "watchline_portfolios"]:
        names[name] = name + portfolios_suffix
    if landlords_table is not None:
        names["wow_landlords"] = landlords_table
    if bldgs_table is not None:
        names["wow_bldgs"] = bldgs_table
        names["wow_bldgs_temporary"] = f"{bldgs_table}_temporary"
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


def build_bldgs(conn, names):
    with conn.cursor() as cur:
        for filename in ["registrations_with_contacts.sql", "create_bldgs_table.sql"]:
            print(f"Running {filename}...")
            cur.execute(sql_file(filename, names))


def build_landlords(conn, names):
    # Imported here because it loads Geosupport on import.
    from portfoliograph.standardize import populate_landlords_table

    with conn.cursor() as cur:
        cur.execute(sql_file("create_landlords_table.sql", names))
    populate_landlords_table(conn, table=names["wow_landlords"])


def build_portfolios(
    conn, names, add_splink_edges, mask_addresses, curated=None, add_deed_edges=False
):
    from portfoliograph.graph import build_connections_table
    from portfoliograph.table import populate_portfolios_table

    with conn.cursor() as cur:
        build_connections_table(
            cur,
            landlords_table=names["wow_landlords"],
            connections_table=names["landlords_with_connections"],
        )
    build_edges(conn, names, add_splink_edges, mask_addresses, curated, add_deed_edges)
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
    conn, names, add_splink_edges, mask_addresses, curated=None, add_deed_edges=False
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
        curated=curated,
        curated_nodes_table=names["watchline_curated_nodes"],
        add_deed_edges=add_deed_edges,
        deed_nodes_table=names["watchline_deed_nodes"],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=list(OUTPUTS))
    parser.add_argument("--suffix", required=True, help="e.g. _local")
    parser.add_argument(
        "--portfolios-suffix", help="suffix for both portfolios tables, if different"
    )
    parser.add_argument(
        "--landlords-table", help="existing table for the portfolios step to read"
    )
    parser.add_argument("--bldgs-table", help="full name for the bldgs step output")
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
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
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

    if not args.database_url:
        parser.error("set DATABASE_URL or pass --database-url")
    if args.landlords_table is not None and args.step != "portfolios":
        # The landlords step drops and recreates its table.
        parser.error("--landlords-table is only for the portfolios step")
    if args.no_mask and args.step not in ["portfolios", "edges"]:
        parser.error("--no-mask is only for these steps: portfolios, edges")
    if args.no_deed and args.step not in ["portfolios", "edges"]:
        parser.error("--no-deed is only for these steps: portfolios, edges")
    if args.bldgs_table is not None and args.step != "bldgs":
        parser.error("--bldgs-table is only for the bldgs step")
    for option, steps in [
        ("connections_table", ["portfolios", "edges"]),
        ("portfolios_table", ["portfolios"]),
        ("watchline_portfolios_table", ["portfolios"]),
        ("edges_table", ["portfolios", "edges"]),
        ("watchline_edges_table", ["portfolios", "edges"]),
        ("curated_nodes_table", ["portfolios", "edges"]),
        ("deed_nodes_table", ["portfolios", "edges"]),
        ("curated", ["portfolios", "edges"]),
    ]:
        if getattr(args, option) is not None and args.step not in steps:
            flag = "--" + option.replace("_", "-")
            parser.error(f"{flag} is only for these steps: {', '.join(steps)}")
    try:
        names = table_names(
            args.suffix,
            portfolios_suffix=args.portfolios_suffix,
            landlords_table=args.landlords_table,
            bldgs_table=args.bldgs_table,
            connections_table=args.connections_table,
            portfolios_table=args.portfolios_table,
            edges_table=args.edges_table,
            watchline_edges_table=args.watchline_edges_table,
            watchline_portfolios_table=args.watchline_portfolios_table,
            curated_nodes_table=args.curated_nodes_table,
            deed_nodes_table=args.deed_nodes_table,
        )
        # Read before connecting, so a bad file fails right away.
        curated = None if args.curated is None else load_curated(args.curated)
    except (OSError, ValueError) as e:
        parser.error(str(e))
    outputs = [names[name] for name in OUTPUTS[args.step]]

    conn = psycopg2.connect(args.database_url)
    try:
        # One transaction per step, so a failure leaves nothing half built.
        with conn:
            if args.role is not None:
                set_role(conn, args.role)
            found = existing_tables(conn, outputs)
            if found and not args.replace:
                parser.error(f"already exists: {', '.join(found)} (see --replace)")
            if args.step == "bldgs":
                build_bldgs(conn, names)
            elif args.step == "landlords":
                build_landlords(conn, names)
            elif args.step == "portfolios":
                build_portfolios(
                    conn,
                    names,
                    not args.no_splink,
                    not args.no_mask,
                    curated,
                    not args.no_deed,
                )
            else:
                build_edges(
                    conn,
                    names,
                    not args.no_splink,
                    not args.no_mask,
                    curated,
                    not args.no_deed,
                )
    finally:
        conn.close()
    print(f"Built {', '.join(outputs)}.")


if __name__ == "__main__":
    main()
