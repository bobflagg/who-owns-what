"""Build the portfolio tables under suffixed names in an existing NYCDB database.

For example, `--suffix _local` creates wow_bldgs_local, wow_landlords_local,
landlords_with_connections_local and wow_portfolios_local (plus
hpd_registrations_with_contacts_local, which wow_bldgs is built from).

Any output can instead be named in full. For example, to build the standard
names from an existing wow_landlords, which is only read:

  bldgs --suffix _local --bldgs-table wow_bldgs
  portfolios --suffix _local --landlords-table wow_landlords
      --connections-table landlords_with_connections
      --portfolios-table wow_portfolios --no-splink
  portfolios --suffix _local --landlords-table wow_landlords
      --connections-table landlords_with_connections
      --portfolios-suffix _splink

Every portfolios build drops and recreates the connections table. Other existing
outputs are only replaced with --replace.

Steps, in order:

  bldgs       needs psycopg2 and the NYCDB datasets used by create_bldgs_table.sql
  landlords   needs Geosupport (see Dockerfile.landlords)
  portfolios  needs networkx and nyc-landlord-resolution
  edges       the same; reads the connections table the portfolios step wrote
"""
import argparse
import os
from pathlib import Path
from typing import Dict, List, Optional

import psycopg2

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
]

OUTPUTS = {
    "bldgs": ["hpd_registrations_with_contacts", "wow_bldgs"],
    "landlords": ["wow_landlords"],
    # landlords_with_connections is also written, but it's an intermediate derived
    # from wow_landlords, so every portfolios build regenerates it.
    "portfolios": ["wow_portfolios"],
    "edges": ["wow_edges"],
}


def table_names(
    suffix: str,
    portfolios_suffix: Optional[str] = None,
    landlords_table: Optional[str] = None,
    bldgs_table: Optional[str] = None,
    connections_table: Optional[str] = None,
    portfolios_table: Optional[str] = None,
    edges_table: Optional[str] = None,
) -> Dict[str, str]:
    if portfolios_suffix is not None and portfolios_table is not None:
        raise ValueError("Give a portfolios suffix or a portfolios table, not both")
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
    names["wow_portfolios"] = "wow_portfolios" + portfolios_suffix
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


def build_portfolios(conn, names, add_splink_edges):
    from portfoliograph.table import populate_portfolios_table

    with conn.cursor() as cur:
        cur.execute(sql_file("create_portfolios_table.sql", names))
    populate_portfolios_table(
        conn,
        table=names["wow_portfolios"],
        add_splink_edges=add_splink_edges,
        landlords_table=names["wow_landlords"],
        connections_table=names["landlords_with_connections"],
    )


def build_edges(conn, names, add_splink_edges):
    from portfoliograph.edges import populate_edges_table

    populate_edges_table(
        conn,
        table=names["wow_edges"],
        connections_table=names["landlords_with_connections"],
        add_splink_edges=add_splink_edges,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=list(OUTPUTS))
    parser.add_argument("--suffix", required=True, help="e.g. _local")
    parser.add_argument(
        "--portfolios-suffix", help="suffix for wow_portfolios, if different"
    )
    parser.add_argument(
        "--landlords-table", help="existing table for the portfolios step to read"
    )
    parser.add_argument("--bldgs-table", help="full name for the bldgs step output")
    parser.add_argument(
        "--connections-table", help="full name for the connections table"
    )
    parser.add_argument("--portfolios-table", help="full name for wow_portfolios")
    parser.add_argument("--edges-table", help="full name for the edges step output")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    parser.add_argument(
        "--replace", action="store_true", help="rebuild tables that already exist"
    )
    parser.add_argument("--no-splink", action="store_true")
    args = parser.parse_args()

    if not args.database_url:
        parser.error("set DATABASE_URL or pass --database-url")
    if args.landlords_table is not None and args.step != "portfolios":
        # The landlords step drops and recreates its table.
        parser.error("--landlords-table is only for the portfolios step")
    if args.bldgs_table is not None and args.step != "bldgs":
        parser.error("--bldgs-table is only for the bldgs step")
    for option, steps in [
        ("connections_table", ["portfolios", "edges"]),
        ("portfolios_table", ["portfolios"]),
        ("edges_table", ["edges"]),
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
        )
    except ValueError as e:
        parser.error(str(e))
    outputs = [names[name] for name in OUTPUTS[args.step]]

    conn = psycopg2.connect(args.database_url)
    try:
        # One transaction per step, so a failure leaves nothing half built.
        with conn:
            found = existing_tables(conn, outputs)
            if found and not args.replace:
                parser.error(f"already exists: {', '.join(found)} (see --replace)")
            if args.step == "bldgs":
                build_bldgs(conn, names)
            elif args.step == "landlords":
                build_landlords(conn, names)
            elif args.step == "portfolios":
                build_portfolios(conn, names, not args.no_splink)
            else:
                build_edges(conn, names, not args.no_splink)
    finally:
        conn.close()
    print(f"Built {', '.join(outputs)}.")


if __name__ == "__main__":
    main()
