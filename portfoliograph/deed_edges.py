"""Link landlords whose buildings were conveyed together on one ACRIS deed.

Buildings bought on one deed had one buyer, whatever their companies are called, so
this joins owners that names, addresses and Splink can't. A deed counts if either:

* held: it is still the latest deed of several of its lots; or
* restructured: its buyer later conveyed lots for a nominal amount to companies
  that hold little else, as when each building is moved into its own LLC.

Deeds with public, housing-program or institutional parties, and deeds mostly of
co-op or condo lots, link people who aren't co-owners, so they're left out.

Ported from the beneficial-ownership-resolution project (bor/deed_edges.py).
"""
import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Set

SQL_DIR = Path(__file__).parent.resolve() / "sql"

# The same as Splink edges.
DEED_WEIGHT = 10.0

# A deed of more lots than this is a bulk or institutional transfer.
MIN_PARCELS, MAX_PARCELS = 2, 25
# A node on more qualifying deeds than this is a serial co-investor, whose links
# would chain unrelated partners together.
DEED_HUB_CAP = 20
# A restructured lot's new owner must have received at most this many lots.
SUCCESSOR_MAX = 3
# The most, in dollars, a conveyance can be recorded at and still be a restructuring
# rather than a sale. A missing amount doesn't count.
NOMINAL_MAX = 100
# Only look for restructuring of deeds at least this recent.
RESTRUCT_MIN_DATE = date(2005, 1, 1)

# A deed with a grantor or grantee containing one of these is left out. Words like
# TRUST, CORP or UNIVERSITY are too broad: they're in many private owners' names.
PARTY_KEYWORDS = (
    # Public and affordable housing.
    "HPD",
    "HOUSING PRESERVATION",
    "DEPARTMENT OF HOUSING",
    "CITY OF NEW YORK",
    "HDFC",
    "HOUSING DEVELOPMENT FUND",
    "HOUSING AUTHORITY",
    "NYCHA",
    "NEIGHBORHOOD PARTNERSHIP",
    "MUTUAL HOUSING",
    "H.E.L.P",
    "RESTORATION",
    "SETTLEMENT",
    "LAND BANK",
    "COMMISSIONER OF FINANCE",
    "SECRETARY OF HOUSING",
    # Other institutions.
    "AUTHORITY",
    "BANK",
    "HOSPITAL",
    "URBAN DEVELOPMENT",
    "STATE OF NEW YORK",
    "REDEVELOPMENT",
    "LAND TRUST",
    "TRUSTEES OF",
    "FANNIE MAE",
    "FREDDIE MAC",
)
# A broader screen for grantees of restructured deeds, which the nominal amount and
# successor size already narrow.
INSTITUTIONAL_GRANTEE = re.compile(
    "HDFC|HOUSING DEVELOPMENT FUND|HOUSING AUTHORITY|NYCHA|CITY OF NEW YORK|BANK|"
    "FANNIE|FREDDIE|AUTHORITY|CHURCH|FOUNDATION|UNIVERSITY|COLLEGE|TRUSTEES|HOSPITAL",
    re.I,
)


class LatestDeed(NamedTuple):
    doc: str
    grantors: Set[str]
    grantee: str
    amount: Optional[int]


def fold_name(name: Optional[str]) -> str:
    """An entity name as compared between deeds: uppercase letters and digits only."""
    return re.sub(r"[^A-Z0-9]", "", (name or "").upper())


def is_nominal(amount: Optional[int]) -> bool:
    return amount is not None and amount <= NOMINAL_MAX


def co_owned_lots(
    doc: str,
    bbls: Sequence[str],
    grantees: Set[str],
    latest: Dict[str, LatestDeed],
    successor_sizes: Dict[str, int],
) -> List[str]:
    """The lots of deed `doc` that its `grantees` still hold, directly or restructured."""
    kept = []
    for bbl in bbls:
        deed = latest.get(bbl)
        if deed is None:
            continue
        if deed.doc == doc or (
            deed.grantors & grantees
            and successor_sizes.get(deed.grantee, SUCCESSOR_MAX + 1) <= SUCCESSOR_MAX
            and is_nominal(deed.amount)
        ):
            kept.append(bbl)
    return kept


def deed_nodes(
    deeds: Dict[str, Set[str]], contacts: Sequence[Any]
) -> Dict[str, List[int]]:
    """Map each deed's lots to nodeids, keeping deeds that link at least two nodes.

    `contacts` are the rows from graph.load_contacts. Hub nodes are removed.
    """
    nodes_of: Dict[str, Set[int]] = {}
    for contact in contacts:
        for bbl in contact.bbls:
            nodes_of.setdefault(bbl, set()).add(contact.nodeid)

    groups = {}
    for doc, bbls in deeds.items():
        nodeids: Set[int] = set().union(*(nodes_of.get(bbl, set()) for bbl in bbls))
        if len(nodeids) > 1:
            groups[doc] = nodeids

    counts = Counter(nodeid for nodeids in groups.values() for nodeid in nodeids)
    hubs = {nodeid for nodeid, count in counts.items() if count > DEED_HUB_CAP}
    return {
        doc: sorted(nodeids - hubs)
        for doc, nodeids in groups.items()
        if len(nodeids - hubs) > 1
    }


def _query(cursor, filename: str, params: Dict[str, Any]) -> List[Any]:
    sql = (SQL_DIR / filename).read_text()
    if "{coop}" in sql:
        sql = sql.replace("{coop}", (SQL_DIR / "deed_coop.sql").read_text())
    cursor.execute(sql, params)
    return cursor.fetchall()


def _restructured_deeds(cursor, params: Dict[str, Any]) -> Dict[str, Set[str]]:
    joint = [
        (doc, bbls, {fold_name(name) for name in grantees})
        for doc, bbls, grantees in _query(cursor, "deed_joint.sql", params)
        if grantees
        and not any(INSTITUTIONAL_GRANTEE.search(name or "") for name in grantees)
    ]
    if not joint:
        return {}

    bbls = sorted({bbl for _, lots, _ in joint for bbl in lots})
    latest = {
        bbl: LatestDeed(
            doc,
            {fold_name(name) for name in grantors or []},
            fold_name(grantee),
            amount,
        )
        for bbl, doc, grantors, grantee, amount in _query(
            cursor, "deed_latest.sql", {**params, "bbls": bbls}
        )
    }
    entities = sorted({deed.grantee for deed in latest.values() if deed.grantee})
    sizes = {
        entity: count
        for entity, count in _query(
            cursor, "deed_successor_sizes.sql", {"entities": entities}
        )
    }

    deeds = {}
    for doc, lots, grantees in joint:
        kept = co_owned_lots(doc, lots, grantees, latest, sizes)
        if len(kept) > 1:
            deeds[doc] = set(kept)
    return deeds


def deed_node_groups(
    cursor, contacts: Sequence[Any], as_of: Optional[date] = None
) -> Dict[str, List[int]]:
    """Return the nodeids each qualifying deed links, by ACRIS document id.

    Deeds after `as_of` (default today) are ignored. Only reads the database.
    """
    params = {
        "as_of": as_of or date.today(),
        "min_date": RESTRUCT_MIN_DATE,
        "min_parcels": MIN_PARCELS,
        "max_parcels": MAX_PARCELS,
        "keywords": [f"%{keyword}%" for keyword in PARTY_KEYWORDS],
    }
    print("Finding deeds that link landlords")
    deeds = {doc: set(bbls) for doc, bbls in _query(cursor, "deed_held.sql", params)}
    for doc, bbls in _restructured_deeds(cursor, params).items():
        deeds.setdefault(doc, set()).update(bbls)

    groups = deed_nodes(deeds, contacts)
    print(f"{len(groups)} deeds link landlords")
    return groups
