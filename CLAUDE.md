# CLAUDE.md

## Focus

The portfolio pipeline: how landlord records are linked into portfolios.
Read `portfoliograph/README.md` before changing it.

Read in this order:

1. `build_local_tables.py`: entry point; steps `bldgs`, `landlords`, `portfolios`, `edges`
2. `portfoliograph/sql/landlords_with_connections.sql`: how nodes and edges are defined
3. `portfoliograph/graph.py`: graph building and splitting
4. `portfoliograph/splink_edges.py`: the Splink edges
5. `portfoliograph/table.py`: writing the portfolios

Also in `portfoliograph/`: `standardize.py` (Geosupport), `edges.py` (writes the edges tables
the graphs are built from), `masked_addresses.py` (shared offices), `table_names.py`
(renames tables in SQL), `landlord_index.py` (Algolia search, not linking).
Table definitions are split between `sql/` and `portfoliograph/sql/`.

## Out of scope unless asked

- The Django app (`project/`) and the frontend (`client/`).
- Building Alerts, the account system, and translations.
- `goodcause/`, `ocaevictions/`, `jfauthprovider/`, `signature/`.

## Data

- The local `watchline` database may be written with `build_local_tables.py`.
- These write to the database: every `build_local_tables.py` step, `dbtool.py builddb`,
  `build_connections_table()`, `populate_edges_table()` and `populate_portfolios_table()`.
- `docs/WATCHLINE.md` (untracked, not for this branch) covers refreshing that database.
  Do not read it, edit it, or add it to git.
- Portfolio results can vary between runs (Splink, and unseeded Louvain). Say so when
  comparing counts.
- Before renaming a table, check `RENAMED` in `build_local_tables.py` and search `sql/`,
  `portfoliograph/` and `dbtool.py` for the name.

## Commands

Run from the repo root. Use the versions in `requirements-dev.txt`; CI runs these four:

```bash
black --check .
flake8
mypy .
pytest
```

`pytest` needs Postgres with PostGIS. Set `DATABASE_URL` and `TEST_DATABASE_URL` (see
`.env.sample`), and `CI=true` if Geosupport isn't installed. It drops and recreates the test
database, so never point it at `watchline`.

## Rules

- Do not commit unless asked.
- Never commit `.env`.
- `ignore-this-directory/` is off limits. Do not read, search, list, edit, or add it to git,
  and do not use it as a source for anything.
- Say which tables a SQL change affects before making it.
