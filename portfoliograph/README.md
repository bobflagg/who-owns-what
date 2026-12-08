# Portfolio pipeline

1. `wow_landlords`: one HPD contact per building (`sql/landlords_to_standardize.sql`),
   address standardized by `standardize.py`.
2. `landlords_with_connections`: one node per distinct name and address, with
   name and address matches, and `is_masked` for shared office addresses.
3. `edges.py`: writes an edges table from the connections table.
4. `graph.py`: loads the graph from the connections and edges tables, takes connected
   components, and splits those over 300 buildings with Louvain (resolution 0.1).
5. `table.py`: writes the portfolios table and links split siblings.

`build_local_tables.py` builds two sets from one connections table:

| Edges | Portfolios | Links |
|---|---|---|
| `wow_edges` | `wow_portfolios` | name and address matches, as in the original WoW |
| `watchline_edges` | `watchline_portfolios` | name matches, unmasked address matches, Splink (weight 10) |

`dbtool.py builddb` builds only the first set.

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

## Things that surprise people

- `dbtool.py builddb` recreates `wow_landlords` but doesn't fill it.
  Use `build_local_tables.py` (usage in the root `README.md`).
- `nodeid` follows the sort order of name and address. Rebuilding from the same
  `wow_landlords` keeps it, but after a data refresh one new landlord shifts later ids.
- Both sets share `nodeid`s only while they come from the same connections table.
- The `edges` step leaves the portfolios tables stale. Run `portfolios` afterwards.
- A graph uses one edge per pair: name, else address, else Splink. So a pair with a name or
  address edge keeps the lower weight. The edges tables keep every type.
- Between the two sets, portfolios can merge (Splink) or split (masking), and Louvain
  splitting can move things either way.
- The Splink model lives in `nlr` (`nyc-landlord-resolution`, pinned in
  `requirements-dev.txt`). `test_splink_edges.py` stubs it if missing. It crashes on very
  small data, so Splink is off unless asked for.
- Other readers of these tables: `sql/create_indicators_table.sql`,
  `sql/create_gce_common.sql`, `sql/create_gce_screener.sql`, `landlord_index.py`.
- Add new SQL files that name these tables to `SQL_FILES` in `test_table_names.py`.
