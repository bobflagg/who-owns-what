# Refreshing the watchline database

This refreshes the local `watchline` Postgres database with the latest NYCDB data and builds the WoW landlord tables. Run everything from the repo root on the `watchline` branch.

Before you start:

- Postgres is running on `localhost:5432`, with database `watchline` and user/password `wow`.
- The upstream nycdb venv is installed at `~/.venvs/nycdb-main`. See the top of the `Makefile` for the install command.
- Docker is running and the `watchline-geosupport:latest` image is built (only needed for step 3).

```bash
cd ~/git-alt/who-owns-what
git checkout watchline
```

## 1. Reload the NYCDB tables

Each dataset downloads its CSVs first, then drops and reloads its tables. If a download fails, the existing tables stay in place.

| Make target | Tables it loads |
|---|---|
| `make reload-pluto_latest` | `pluto_latest` |
| `make reload-hpd_registrations` | `hpd_registrations`, `hpd_contacts` |
| `make reload-hpd_violations` | `hpd_violations` |
| `make reload-hpd_complaints` | `hpd_complaints_and_problems` |
| `make reload-hpd_litigations` | `hpd_litigations` |
| `make reload-dos_active_corporations` | `dos_active_corporations` |
| `make reload-acris` | `real_property_master`, `real_property_parties`, `real_property_legals` (plus the other acris tables) |

Run them one at a time, and log each run to a file so you can check it later:

```bash
make reload-pluto_latest 2>&1 | tee reload-pluto_latest.log
make reload-hpd_registrations 2>&1 | tee reload-hpd_registrations.log
make reload-hpd_violations 2>&1 | tee reload-hpd_violations.log
make reload-hpd_complaints 2>&1 | tee reload-hpd_complaints.log
make reload-hpd_litigations 2>&1 | tee reload-hpd_litigations.log
make reload-dos_active_corporations 2>&1 | tee reload-dos_active_corporations.log
make reload-acris 2>&1 | tee reload-acris.log
```

Notes:

- The HPD downloads are large (several GB) and nycdb can't resume them. If a download fails with a connection reset, run the same target again and it starts over.
- `reload-acris` resumes after a dropped connection and skips files it has already downloaded. To get newer acris data, delete the `nycdb/data/acris_*.csv` files first.
- To refresh everything in one command, run `make update-watchline`. It runs all of the reloads above in order and takes hours.

## 2. Check the row counts

```bash
PGPASSWORD=wow psql -h localhost -U wow -d watchline -tAc "select 'pluto_latest', count(*) from pluto_latest union all select 'hpd_violations', count(*) from hpd_violations union all select 'hpd_complaints_and_problems', count(*) from hpd_complaints_and_problems"
```

Each count should match the row count in its log or CSV.

## 3. Build the WoW landlord tables

Run this only after step 1 has finished. It rebuilds `wow_landlords` and `landlords_with_connections`.

```bash
make wow-landlord-tables 2>&1 | tee wow-landlord-tables.log
```

This takes a while. It standardizes each landlord address through the Geosupport container, then builds the connections table.
