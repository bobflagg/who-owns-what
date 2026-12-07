# CLAUDE.md

## Focus

The portfolio pipeline: how landlord records are linked into portfolios.

- `portfoliograph/`: `graph.py` (build the graph, split large clusters), `edges.py` and `splink_edges.py` (CONNECTED_BY_SPLINK edges), `landlord_index.py`, `standardize.py`, `table.py`, `table_names.py`.
- `portfoliograph/sql/`: the SQL that builds the landlord, connection and edge tables.
- `build_local_tables.py`: the entry point. Steps: `bldgs`, `landlords`, `portfolios`, `edges`.
- `tests/test_splink_edges.py`, `tests/test_table_names.py`, `tests/test_sql.py`.

## Out of scope unless asked

- The Django app (`project/`) and the frontend (`client/`).
- Building Alerts, the account system, and translations.
- `goodcause/`, `ocaevictions/`, `jfauthprovider/`, `signature/`.

## Data

- The local `watchline` database is read-only for this work. Do not write to it.
- `docs/WATCHLINE.md` covers refreshing that database. It names the `watchline` branch, which is not this checkout's branch.
- Splink results vary slightly between runs. Say so when comparing counts.
- Check `portfoliograph/table_names.py` before renaming any table.

## Commands

Run from the repo root:

```bash
black --check .
flake8
mypy .
pytest
```

`pytest` needs Postgres. Set `DATABASE_URL` and `TEST_DATABASE_URL` (see `.env.sample`).

## Rules

- Do not commit unless asked.
- Never commit `.env`.
- Say which tables a SQL change affects before making it.
