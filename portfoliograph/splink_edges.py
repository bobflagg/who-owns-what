"""portfoliograph/splink_edges.py

Splink same-owner edges for the portfolio graph — the CONNECTED_BY_SPLINK contribution.

WoW already links landlord nodes by matching *names* and *business addresses*, then
clusters with WCC + recursive Louvain. Its blind spot: it can't bridge an owner's own
fragments when a business-address typo or a second office defeats the address match
(a single owner can show as ~6 portfolios instead of 1). This module resolves HPD owner
contacts into probabilistic entities (precision-first record linkage) and adds ONE more
edge type — ``type="splink"`` — between the nodes that resolve to the same owner. WCC and
Louvain are unchanged; they just cluster a graph that now has a third, high-confidence
edge.

Because edges only ADD, connected components can only merge, never split: an existing
address-nexus portfolio (a shell operation sharing one managing office) is preserved,
while an owner's scattered offices collapse into one.

Resolution engine: ``nyc-landlord-resolution`` (``pip install``) — an extracted,
gold-set-validated Splink model (name-anchored blocking + first-name & common-name
vetoes), so it never fuses namesakes. Two functions are used here:

    nlr.resolve_entities(conn) -> Resolution
        Resolve HPD owner contacts. Runs the full population once (~1-2 min).
    nlr.owner_maps(res) -> (base, final): dict[(NAME, bbl), owner_id]
        For every (normalized owner name, bbl), the owner entity before and after the
        shared-corporation pass.
"""
from collections import Counter, defaultdict
from typing import Dict, FrozenSet, List, NamedTuple, Set, Tuple

from nlr import normalize_name, owner_maps, resolve_entities
from nlr.resolve import DEFAULT_THRESHOLD
from nlr.splink_source import AGGREGATOR_DEGREE

# Two tuning levers, both safe (edges only ever ADD, never remove):
#   * SPLINK_WEIGHT — outweighs name (~1.5) / address (~1.0) links so Louvain keeps a
#     resolved owner's nodes together if it splits an oversized (> MAX_SIZE) component.
#   * the resolution's recall lives in the ENGINE (owner_index's training slice; see the
#     PR notes). Both affect *how much* consolidation, never whether namesakes get fused.
SPLINK_WEIGHT = 10.0

# The same for CONNECTED_BY_COMPANY: nodes whose owners nlr merged only because they share a
# corporate co-owner (its feedback pass), not because the Splink model matched them.
COMPANY_WEIGHT = 10.0

Pair = Tuple[int, int]


class OwnerEdges(NamedTuple):
    splink: List[Pair]
    company: List[Pair]
    # (corporation, nodeid): the corporations behind the company pairs.
    corporations: List[Tuple[str, int]]


def _node_owners(contacts, owners) -> Dict[int, int]:
    """The owner of each node that has one: the plurality across its bbls.

    The join is exact on ``(owner name, bbl)``: both sides carry it, from the same HPD
    registration.
    """
    node_owner = {}
    for c in contacts:
        votes = Counter(owners.get((normalize_name(c.name), bbl)) for bbl in c.bbls)
        votes.pop(None, None)
        if votes:
            node_owner[c.nodeid] = votes.most_common(1)[0][0]
    return node_owner


def _group(node_owner) -> Dict[int, List[int]]:
    by_owner = defaultdict(list)
    for nodeid, owner in sorted(node_owner.items()):
        by_owner[owner].append(nodeid)
    return by_owner


def _pairs(by_owner) -> Set[Pair]:
    """Every pair of nodes (smaller id first) under one owner."""
    pairs: Set[Pair] = set()
    for nodeids in by_owner.values():
        for i in range(len(nodeids)):
            for j in range(i + 1, len(nodeids)):
                pairs.add((nodeids[i], nodeids[j]))
    return pairs


def _merges(trace, blocked: FrozenSet[str]) -> List[Tuple[int, int, List[str]]]:
    """The feedback merges that count: base clusters, and the corporations that join them.

    Corporations in `blocked` don't count, and a merge left with none is dropped. The
    trace names base clusters, which are the owner ids of the base map.
    """
    feedback = trace["feedback"]
    merges = []
    for _, row in feedback[feedback["outcome"] == "accepted"].iterrows():
        corps = [c for c in row["shared_corps"] if c not in blocked]
        if corps:
            merges.append((row["base_cluster_l"], row["base_cluster_r"], corps))
    return merges


def _merged_owners(node_owner, merges) -> Dict[int, int]:
    """`node_owner` with its base owners merged by `merges` (a union-find on owner ids)."""
    parent: Dict[int, int] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for left, right, _ in merges:
        parent[find(left)] = find(right)
    return {nodeid: find(owner) for nodeid, owner in node_owner.items()}


def _corporations(merges, by_base_owner) -> List[Tuple[str, int]]:
    """(corporation, nodeid) for the nodes of both owners of each merge.

    A merge where either owner has no node here links nothing, so it's left out.
    """
    rows: Set[Tuple[str, int]] = set()
    for left, right, corps in merges:
        nodeids = by_base_owner.get(left, []) + by_base_owner.get(right, [])
        if by_base_owner.get(left) and by_base_owner.get(right):
            rows.update((corp, nodeid) for corp in corps for nodeid in nodeids)
    return sorted(rows)


def owner_edges(
    contacts,
    conn,
    *,
    company: bool = True,
    threshold: float = DEFAULT_THRESHOLD,
    mask_hubs: bool = True,
    aggregator_degree: int = AGGREGATOR_DEGREE,
    blocked: FrozenSet[str] = frozenset(),
) -> OwnerEdges:
    """Resolve HPD owners once and return the Splink and company pairs.

    ``contacts`` are the ``ConnectedLandlordRow`` rows (node id == ``contact.nodeid``).
    Splink pairs are nodes in one owner before nlr's shared-corporation pass. Company
    pairs are nodes it merged only through that pass, and are never also Splink pairs.
    ``corporations`` lists the shared corporations behind them. With ``company=False``
    the pass is skipped and there is nothing for it, so corporation-only links are
    dropped, not counted as Splink ones.

    ``threshold``, ``mask_hubs`` and ``aggregator_degree`` are passed to
    ``nlr.resolve_entities``. Company edges ask it to capture its decisions too, which
    is how the corporations are known. A merge whose shared corporations are all in
    ``blocked`` (normalized names, see company_blocklist.py) makes no company edges.
    """
    res = resolve_entities(
        conn,
        threshold=threshold,
        feedback=company,
        capture=company,
        mask_hubs=mask_hubs,
        aggregator_degree=aggregator_degree,
    )
    base, _ = owner_maps(res)
    node_owner = _node_owners(contacts, base)
    by_base_owner = _group(node_owner)
    splink = _pairs(by_base_owner)
    if not company:
        return OwnerEdges(sorted(splink), [], [])
    # Rebuilt from the merges rather than read from nlr's final clusters, so that
    # blocked corporations can be left out. With none blocked the two are the same.
    merges = _merges(res.trace, blocked)
    merged = _group(_merged_owners(node_owner, merges))
    company_pairs = _pairs(merged) - splink
    return OwnerEdges(
        sorted(splink), sorted(company_pairs), _corporations(merges, by_base_owner)
    )
