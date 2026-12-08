"""Hand-verified "same operator" links between landlord nodes.

Name, address and Splink matches can't join an operator's records that share only a
rare name. Each entry in data/curated_connections.json says that a person has checked
that some nodes are run by the same operator, and why. It is not a claim of ownership.
"""
import json
import re
from itertools import combinations
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, NamedTuple, Sequence, Set, Tuple

from .table_names import rename_tables

CURATED_PATH = Path(__file__).parent.resolve() / "data" / "curated_connections.json"

# Splink edges weigh 10 and name and address edges about 2-3. This makes it unlikely,
# but not impossible, that splitting a large portfolio cuts a curated link.
CURATED_WEIGHT = 100.0

# Without BBLs to narrow it, a name matching more nodes than this is too common.
MAX_NODES_BY_NAME = 15

REQUIRED_KEYS = {"id", "label", "names", "evidence"}
OPTIONAL_KEYS = {"bbls"}


class CuratedEntry(NamedTuple):
    id: str
    label: str
    names: FrozenSet[str]
    evidence: str
    bbls: FrozenSet[str]


class CuratedList(NamedTuple):
    source_file: str
    entries: List[CuratedEntry]


def normalize_name(name: str) -> str:
    return " ".join(name.upper().split())


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _parse_entry(raw: Any, position: int) -> CuratedEntry:
    where = f"curated entry {position}"
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: not an object")
    if _is_text(raw.get("id")):
        where = f"curated entry {raw['id']!r}"

    missing = REQUIRED_KEYS - raw.keys()
    if missing:
        raise ValueError(f"{where}: missing {', '.join(sorted(missing))}")
    unknown = raw.keys() - REQUIRED_KEYS - OPTIONAL_KEYS
    if unknown:
        raise ValueError(f"{where}: unknown keys {', '.join(sorted(unknown))}")

    for key in ["id", "label", "evidence"]:
        if not _is_text(raw[key]):
            raise ValueError(f"{where}: {key} must be non-empty text")
    names = raw["names"]
    if not isinstance(names, list) or not names or not all(map(_is_text, names)):
        raise ValueError(f"{where}: names must be a non-empty list of names")
    bbls = raw.get("bbls", [])
    if not isinstance(bbls, list) or not all(
        isinstance(bbl, str) and re.fullmatch(r"[0-9]{10}", bbl) for bbl in bbls
    ):
        raise ValueError(f"{where}: bbls must be a list of 10-digit strings")

    return CuratedEntry(
        id=raw["id"],
        label=raw["label"],
        names=frozenset(map(normalize_name, names)),
        evidence=raw["evidence"],
        bbls=frozenset(bbls),
    )


def load_curated(path: Path = CURATED_PATH) -> CuratedList:
    """Read and validate a curated connections file."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON: {e}")
    if (
        not isinstance(data, dict)
        or data.keys() != {"owners"}
        or not isinstance(data["owners"], list)
    ):
        raise ValueError(f'{path} must be an object with only an "owners" list')

    entries = [_parse_entry(raw, i) for i, raw in enumerate(data["owners"], 1)]
    ids: Set[str] = set()
    for entry in entries:
        if entry.id in ids:
            raise ValueError(f"duplicate curated entry id {entry.id!r}")
        ids.add(entry.id)
    return CuratedList(str(path), entries)


def match_curated(
    contacts: Sequence[Any], entries: Sequence[CuratedEntry]
) -> Dict[str, List[int]]:
    """Return the nodeids each entry matches, by entry id.

    `contacts` are the rows from graph.load_contacts. A node matches on its name and,
    if the entry lists BBLs, on having at least one of them.
    """
    by_name: Dict[str, List[Any]] = {}
    for contact in contacts:
        by_name.setdefault(normalize_name(contact.name), []).append(contact)

    matches = {}
    for entry in entries:
        nodeids = sorted(
            contact.nodeid
            for name in entry.names
            for contact in by_name.get(name, [])
            if not entry.bbls or entry.bbls.intersection(contact.bbls)
        )
        if not entry.bbls and len(nodeids) > MAX_NODES_BY_NAME:
            raise ValueError(
                f"curated entry {entry.id!r} matches {len(nodeids)} nodes by name "
                f"alone (limit {MAX_NODES_BY_NAME}): list bbls to narrow it"
            )
        print(f"Curated entry {entry.id!r} matches {len(nodeids)} nodes")
        if len(nodeids) < 2:
            print(f"WARNING: curated entry {entry.id!r} links nothing")
        matches[entry.id] = nodeids
    return matches


def curated_pairs(matches: Dict[str, List[int]]) -> List[Tuple[int, int]]:
    """Every pair of nodes within an entry, once each, with the lower nodeid first."""
    pairs: Set[Tuple[int, int]] = set()
    for nodeids in matches.values():
        pairs.update(combinations(sorted(nodeids), 2))
    return sorted(pairs)


def report_splits(
    cursor, nodes_table: str, portfolios_table: str
) -> List[Tuple[str, int]]:
    """Warn about entries whose nodes ended up in more than one portfolio."""
    sql = """
        WITH portfolio_nodes AS (
            SELECT p.ctid AS portfolio, (node->>'id')::bigint AS nodeid
            FROM wow_portfolios AS p
            CROSS JOIN LATERAL json_array_elements(p.graph->'nodes') AS node
            WHERE node->>'type' = 'owner'
        )
        SELECT entry_id, count(DISTINCT portfolio)
        FROM watchline_curated_nodes
        JOIN portfolio_nodes USING (nodeid)
        GROUP BY entry_id
        HAVING count(DISTINCT portfolio) > 1
        ORDER BY entry_id
    """
    names = {"wow_portfolios": portfolios_table, "watchline_curated_nodes": nodes_table}
    cursor.execute(rename_tables(sql, names))
    splits = [(entry_id, count) for entry_id, count in cursor.fetchall()]
    for entry_id, count in splits:
        print(f"WARNING: curated entry {entry_id!r} is split over {count} portfolios")
    return splits
