# Portfolio pipeline

1. `wow_landlords`: one HPD contact per building (`sql/landlords_to_standardize.sql`),
   address standardized by `standardize.py`.
2. `landlords_with_connections`: one node per distinct name and address, with
   name and address matches.
3. `graph.py`: adds Splink edges (weight 10), takes connected components, and splits
   those over 300 buildings with Louvain (resolution 0.1).
4. `table.py`: writes `wow_portfolios` and links split siblings.

`edges.py` separately writes `wow_edges` from the connections table.

## Things that surprise people

- `dbtool.py builddb` recreates `wow_landlords` but doesn't fill it.
  Use `build_local_tables.py` (usage in the root `README.md`).
- `nodeid` is not stable across rebuilds. It comes from `row_number() OVER ()` with no
  ordering, so don't compare it across builds.
- Splink edges only merge connected components, but final portfolios can still
  differ in either direction after Louvain splitting.
- In the portfolio graph, a pair that already has a name or address edge gets no
  Splink edge, so it keeps the lower weight. `wow_edges` keeps every type.
- The Splink model lives in `nlr` (`nyc-landlord-resolution`, pinned in
  `requirements-dev.txt`). `test_splink_edges.py` stubs it if missing.
- Other readers of these tables: `sql/create_indicators_table.sql`,
  `sql/create_gce_common.sql`, `sql/create_gce_screener.sql`, `landlord_index.py`.
- Add new SQL files that name these tables to `SQL_FILES` in `test_table_names.py`.
