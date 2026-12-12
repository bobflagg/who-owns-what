"""Corporations that don't show two landlords are the same operator.

nlr's feedback pass links landlords that share a corporate co-owner. Some corporations
are on the buildings of many unrelated owners, such as mortgage servicers and third-party
managers, so sharing one says little. `data/company_blocklist.csv` lists them. A merge
whose shared corporations are all listed is dropped from the company edges; one with
another shared corporation stays.
"""
import csv
from pathlib import Path
from typing import FrozenSet

BLOCKLIST_PATH = Path(__file__).parent.resolve() / "data" / "company_blocklist.csv"


def normalize_corporation(name: str) -> str:
    return " ".join(name.upper().split())


def load_blocklist(path=BLOCKLIST_PATH) -> FrozenSet[str]:
    """The normalized corporation names in the CSV (columns `corporation`, `reason`)."""
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None or {"corporation", "reason"} - set(
            reader.fieldnames
        ):
            raise ValueError(f"{path}: columns must include corporation and reason")
        names = set()
        for line, row in enumerate(reader, 2):
            corporation = normalize_corporation(row["corporation"] or "")
            if not corporation:
                raise ValueError(f"{path}, line {line}: no corporation")
            if not (row["reason"] or "").strip():
                raise ValueError(f"{path}, line {line}: {corporation} needs a reason")
            names.add(corporation)
    return frozenset(names)
