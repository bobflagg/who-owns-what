# Portfolio pipeline

1. `wow_landlords`: one HPD contact per building (`sql/landlords_to_standardize.sql`),
   address standardized by `standardize.py`. It lives in the JustFix database, which
   `build_local_tables.py` only reads.
2. `landlords_with_connections`: one node per distinct name and address, with
   name and address matches, and `is_masked` for shared office addresses. Built in
   the Watchline database from a temporary copy of `wow_landlords`
   (`graph.copy_landlords`), not read from JustFix, whose table has neither
   `is_masked` nor ordered nodeids.
3. `edges.py`: writes an edges table from the connections table, with the Splink, deed
   and curated links if asked for.
4. `graph.py`: loads the graph from the connections and edges tables, takes connected
   components, and splits those over 300 buildings with Louvain (resolution 0.1).
5. `table.py`: writes the portfolios table and links split siblings.

`build_local_tables.py` builds two sets from one connections table, all in the Watchline
database (`WATCHLINE_DATABASE_URL`). Only deed and Splink edges read the JustFix
database (`JUSTFIX_DATABASE_URL`), for ACRIS, PLUTO and HPD contacts:

| Edges | Portfolios | Links |
|---|---|---|
| `wow_edges` | `wow_portfolios` | name and address matches, as in the original WoW |
| `watchline_edges` | `watchline_portfolios` | name matches, unmasked address matches, Splink, company and deeds (weight 10), curated links if asked for (weight 100) |

`dbtool.py builddb` builds only the first set, in one database.

## Masked addresses

`data/masked_addresses.csv` lists management offices, registered agents and mail drops.
In `watchline_edges`, a node at one gets no address edges; its name edges, Splink edges and
buildings stay. `build_local_tables.py portfolios --no-mask` turns this off.

- `network` entries must equal `bizaddr` without `, CITY NY`, so they're per suite.
- `mail_drop` entries cover a whole building and ZIP, after normalizing spelling.

Don't edit that CSV by hand. Rewrite it with `export_masked_addresses.py`, which records
each source's checksum in `data/masked_addresses_sources.csv`. Spellings and blank-ZIP forms
it misses go in `data/masked_address_additions.csv`, which is maintained by hand. Rows with
a `city_state` only match rows without a ZIP in that city.

## Deed edges

`deed_edges.py` links the nodes whose buildings were conveyed together on one ACRIS deed,
which doesn't depend on names. A deed of 2 to 25 lots counts if:

- **held:** it is still the latest deed of at least two of its lots; or
- **restructured:** it is from 2005 or later, and its buyer then conveyed lots for $100 or
  less to companies that have received at most 3 lots.

Left out: deeds with public, housing-program or institutional parties, deeds mostly of
co-op or condo lots, and nodes on more than 20 qualifying deeds. `watchline_deed_nodes`
records which deed linked which nodes. `--no-deed` turns this off.

What to keep in mind:

- A deed shows buildings were bought together, not that they still have one owner.
- The $100 test misses restructurings recorded at market value, and admits sales
  recorded at $0.
- Results depend on how current the ACRIS data is and on the date of the build.

## Company edges

`CONNECTED_BY_COMPANY` links nodes whose owners `nlr` merged only because they share a
corporate co-owner (its feedback pass: a corporation shared by at most 25 landlords, a
rare name, compatible first names). Splink alone left them apart, so a pair that is both
keeps its Splink edge. One `nlr.resolve_entities` run gives both types
(`splink_edges.owner_edges`), so `--no-splink` turns company edges off too.
`--no-company` drops them, and then those links are gone, not counted as Splink ones.

- Like Splink, it says who operates a building, not who owns it.
- A shared corporation can be a third-party manager. `nlr`'s guards are why this is
  limited to rare names. `watchline_company_nodes` records the shared corporations
  and the nodes of the two owners each one joined, so check a link there.
- Mortgage servicers and some managers are on the buildings of many unrelated owners.
  `data/company_blocklist.csv` lists corporations that don't count: a merge whose shared
  corporations are all listed makes no company edges, and one with another shared
  corporation keeps it. Edit it by hand, with a reason for each. `--company-blocklist
  FILE` uses another, and `--no-company-blocklist` lets every corporation count.
- Results vary between runs, as Splink's do.

## Curated connections

`data/curated_connections.json` lists nodes a person has verified are run by the same
operator, for splits that names, addresses and Splink can't close. It is maintained by
hand. A link says who operates a building, not who owns it.

```json
{"owners": [
  {"id": "jane-example",
   "label": "Jane Example",
   "names": ["JANE EXAMPLE", "JANIE EXAMPLE"],
   "evidence": "Why a person verified this, with sources.",
   "bbls": []}
]}
```

Pass `--curated` to the `portfolios` or `edges` step to use it, or `--curated FILE` for
another file. It works with `--no-splink`.

- A node matches if its name is one of `names` (case and spacing don't matter). Names are
  of the one HPD contact chosen per building, so company names don't match.
- `bbls` is optional. If given, a node must also have one of them. A building belongs to
  one node, so list one from every node you mean.
- An entry without `bbls` that matches more than 15 nodes is an error.
- A link brings in everything already connected to each node, including other names.
- Splitting can still cut a curated link in a portfolio over 300 buildings. The build
  warns when an entry ends up in more than one portfolio.
- In a component over 300 buildings, an entry can also move other landlords between
  portfolios. Compare with a build without `--curated` before relying on a new entry.
- The build prints each entry's node count. Check it after a data refresh: it only warns
  when an entry is left with fewer than 2 nodes.
- `watchline_curated_nodes` records the nodes each entry matched, with its evidence.
- Published precision figures for `nlr` don't cover curated links.

Add an entry only with evidence beyond the shared name.

## Things that surprise people

- `dbtool.py builddb` recreates `wow_landlords` but doesn't fill it. For the
  portfolios, `build_local_tables.py` reads it from JustFix (usage in the root `README.md`).
- `nodeid` follows the sort order of name and address. Rebuilding from the same
  `wow_landlords` keeps it, but after a data refresh one new landlord shifts later ids.
- Both sets share `nodeid`s only while they come from the same connections table.
- The `edges` step leaves the portfolios tables stale. Run `portfolios` afterwards.
- A graph uses one edge per pair: curated, else deed, else name, else address, else Splink.
  So a pair with a name or address edge and a Splink one keeps the lower weight. The edges
  tables keep every type. Company ranks after deed and before name.
- Between the two sets, portfolios can merge (Splink, deeds, curation) or split (masking), and Louvain
  splitting can move things either way.
- The Splink model lives in `nlr` (`nyc-landlord-resolution`, pinned in
  `requirements-dev.txt`). `test_splink_edges.py` stubs it if missing. It crashes on very
  small data, so Splink is off unless asked for.
- Other readers of these tables: `sql/create_indicators_table.sql`,
  `sql/create_gce_common.sql`, `sql/create_gce_screener.sql`, `landlord_index.py`.
- Add new SQL files that name these tables to `SQL_FILES` in `test_table_names.py`.
