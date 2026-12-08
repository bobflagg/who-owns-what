"""Shared office addresses that don't link landlords to each other."""
import csv
from pathlib import Path

from psycopg2.extras import execute_values

DATA_DIR = Path(__file__).parent.resolve() / "data"
CSV_PATH = DATA_DIR / "masked_addresses.csv"
SOURCES_PATH = DATA_DIR / "masked_addresses_sources.csv"
# Hand maintained: spellings and blank-ZIP forms of listed mail drops.
ADDITIONS_PATH = DATA_DIR / "masked_address_additions.csv"


def load_masked_addresses(cursor):
    """Create the temporary table that landlords_with_connections.sql reads."""
    cursor.execute(
        """
        DROP TABLE IF EXISTS pg_temp.masked_addresses;
        CREATE TEMPORARY TABLE masked_addresses (
            source text NOT NULL,
            address text NOT NULL,
            zip text NOT NULL,
            city_state text NOT NULL
        );
        """
    )
    with CSV_PATH.open(newline="", encoding="utf-8") as f:
        rows = [(r["source"], r["address"], r["zip"], "") for r in csv.DictReader(f)]
    with ADDITIONS_PATH.open(newline="", encoding="utf-8") as f:
        rows += [
            ("mail_drop", r["address"], r["zip"], r["city_state"])
            for r in csv.DictReader(f)
        ]
    execute_values(cursor, "INSERT INTO masked_addresses VALUES %s", rows)
