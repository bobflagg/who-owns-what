"""Rewrite the shared office address list in portfoliograph/data.

The two sources live in other repositories, so give their paths:

  python -m portfoliograph.export_masked_addresses
      --network-release .../bor-v0.3.0-watchline-2026-10-30.zip
      --mail-drops .../WatchlineOP/data/mail_drop_addresses.csv

Only the address, ZIP and kind are copied.
"""
import argparse
import csv
import hashlib
import io
import zipfile
from pathlib import Path
from typing import Dict, List

from .masked_addresses import CSV_PATH, SOURCES_PATH


def read_network(release: Path) -> List[Dict[str, str]]:
    with zipfile.ZipFile(release) as z:
        [name] = [n for n in z.namelist() if n.endswith("/masked_addresses.csv")]
        text = z.read(name).decode("utf-8")
    return [
        {"source": "network", "address": row["address"], "zip": "", "kind": ""}
        for row in csv.DictReader(io.StringIO(text))
        if row["decision"] == "masked"
    ]


def read_mail_drops(path: Path) -> List[Dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        return [
            {
                "source": "mail_drop",
                "address": row["address_key"],
                "zip": row["zip5"],
                "kind": row["kind"],
            }
            for row in csv.DictReader(f)
        ]


def write_csv(path: Path, rows: List[Dict[str, str]]):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--network-release", type=Path, required=True)
    parser.add_argument("--mail-drops", type=Path, required=True)
    args = parser.parse_args()

    sources = {
        "network": (args.network_release, read_network),
        "mail_drop": (args.mail_drops, read_mail_drops),
    }
    rows: List[Dict[str, str]] = []
    checksums = []
    for source, (path, read) in sources.items():
        found = read(path)
        rows.extend(found)
        checksums.append(
            {
                "source": source,
                "file": path.name,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "entries": str(len(found)),
            }
        )
    write_csv(CSV_PATH, rows)
    write_csv(SOURCES_PATH, checksums)
    print(f"Wrote {len(rows)} addresses to {CSV_PATH}")


if __name__ == "__main__":
    main()
