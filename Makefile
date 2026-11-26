# Refresh the local watchline database with the latest NYCDB data for the
# tables WoW uses from the NYCDB datasets below. This is a subset of what
# `python dbtool.py builddb --update` does: it skips the other dependencies,
# OCA, portfoliograph, and the WoW SQL.
#
# Uses the upstream nycdb build (not the one pinned in requirements-dev.txt),
# because the pinned version can't load the current PLUTO schema.
# Create that venv with:
#   python3 -m venv ~/.venvs/nycdb-main
#   ~/.venvs/nycdb-main/bin/pip install "https://github.com/nycdb/nycdb/archive/1d4f35365979f2470aff19e8fc9fdd6d3607af09.zip#subdirectory=src"
#
# Usage:
#   make update-watchline
#   make reload-pluto_latest            # refresh one dataset
#   make update-watchline DB_PASSWORD=... # override the defaults below

NYCDB ?= $(HOME)/.venvs/nycdb-main/bin/nycdb
DATA_DIR ?= nycdb/data
DB_HOST ?= localhost
DB_PORT ?= 5432
DB_NAME ?= watchline
DB_USER ?= wow
DB_PASSWORD ?= wow

NYCDB_OPTS = -H $(DB_HOST) --port $(DB_PORT) -U $(DB_USER) -P $(DB_PASSWORD) -D $(DB_NAME) --root-dir $(DATA_DIR)

DATASETS = pluto_latest hpd_registrations hpd_violations hpd_complaints hpd_litigations dos_active_corporations acris

# CSV files each dataset writes into $(DATA_DIR). nycdb skips a download when
# the file already exists, so these are deleted first to get current data.
DEST_pluto_latest = pluto_latest.csv
DEST_hpd_registrations = hpd_registrations.csv hpd_contacts.csv
DEST_hpd_violations = hpd_violations.csv
DEST_hpd_complaints = hpd_complaints_and_problems.csv
DEST_hpd_litigations = hpd_litigations.csv
DEST_dos_active_corporations = dos_active_corporations.csv
DEST_acris = acris_*.csv

.PHONY: update-watchline

# Run the datasets one at a time: they share one database and one data dir.
.NOTPARALLEL:

update-watchline: $(addprefix reload-,$(DATASETS))
	@echo "watchline updated with the latest data for: $(DATASETS)"

# Drop the dataset's tables, delete its cached CSVs, then download and load it.
reload-%:
	$(NYCDB) --drop $* $(NYCDB_OPTS)
	rm -f $(addprefix $(DATA_DIR)/,$(DEST_$*))
	$(NYCDB) --download $* $(NYCDB_OPTS)
	$(NYCDB) --load $* $(NYCDB_OPTS)
