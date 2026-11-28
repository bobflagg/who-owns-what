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
#   make wow-landlord-tables            # build wow_landlords and landlords_with_connections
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
# acris is the exception: its files are kept and resumed (see download-acris).
DEST_pluto_latest = pluto_latest.csv
DEST_hpd_registrations = hpd_registrations.csv hpd_contacts.csv
DEST_hpd_violations = hpd_violations.csv
DEST_hpd_complaints = hpd_complaints_and_problems.csv
DEST_hpd_litigations = hpd_litigations.csv
DEST_dos_active_corporations = dos_active_corporations.csv
# acris CSVs as dest:view-id. The view id is the NYC Open Data dataset id from
# nycdb's acris.yml.
ACRIS_FILES = \
	acris_real_property_legals.csv:8h5j-fqxa \
	acris_real_property_master.csv:bnx9-e6tj \
	acris_real_property_parties.csv:636b-3b5g \
	acris_real_property_references.csv:pwkr-dpni \
	acris_real_property_remarks.csv:9p4w-7npp \
	acris_personal_property_legals.csv:uqqa-hym2 \
	acris_personal_property_master.csv:sv7x-dduq \
	acris_personal_property_parties.csv:nbbg-wtuz \
	acris_personal_property_references.csv:6y3e-jcrc \
	acris_personal_property_remarks.csv:fuzi-5ks9 \
	acris_country_codes.csv:j2iz-mwzu \
	acris_document_control_codes.csv:7isb-wh4c \
	acris_property_type_codes.csv:94g4-w6xz \
	acris_ucc_collateral_codes.csv:q9kp-jvxv

.PHONY: update-watchline download-acris reload-acris

# Run the datasets one at a time: they share one database and one data dir.
.NOTPARALLEL:

update-watchline: $(addprefix reload-,$(DATASETS))
	@echo "watchline updated with the latest data for: $(DATASETS)"

# Download the acris CSVs without deleting finished ones. nycdb skips any file
# that already exists, so a download cut off partway looks finished and gets
# loaded. Here each file goes to NAME.csv.part and is renamed to NAME.csv only
# after curl completes. Finished files are skipped on reruns. A partial download
# is resumed when the server supports byte ranges; if it doesn't (curl exit 33),
# that one file is restarted from zero.
# To get newer acris data, delete the acris_*.csv files first.
download-acris:
	@mkdir -p $(DATA_DIR)
	@for pair in $(ACRIS_FILES); do \
	  dest=$${pair%%:*}; id=$${pair#*:}; out=$(DATA_DIR)/$$dest; \
	  if [ -s "$$out" ]; then echo "have $$dest"; continue; fi; \
	  echo "downloading $$dest"; \
	  n=0; while :; do \
	    curl -fL -C - --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
	      -o "$$out.part" "https://data.cityofnewyork.us/api/views/$$id/rows.csv?accessType=DOWNLOAD" && break; \
	    rc=$$?; \
	    n=$$((n+1)); [ $$n -ge 50 ] && { echo "FAILED $$dest (curl exit $$rc): run make again"; exit 1; }; \
	    if [ $$rc -eq 33 ]; then echo "server can't resume $$dest: restarting it"; rm -f "$$out.part"; fi; \
	    echo "curl exit $$rc on $$dest: retry $$n in 10s"; sleep 10; \
	  done; \
	  mv "$$out.part" "$$out"; \
	done

# Download first, so a failed download doesn't leave acris empty in the DB.
reload-acris: download-acris
	$(NYCDB) --drop acris $(NYCDB_OPTS)
	$(NYCDB) --load acris $(NYCDB_OPTS)

# Delete the dataset's cached CSVs, download them, then drop and reload the
# tables. Download comes before the drop, so a failed download leaves the
# existing tables in place instead of empty.
reload-%:
	rm -f $(addprefix $(DATA_DIR)/,$(DEST_$*))
	$(NYCDB) --download $* $(NYCDB_OPTS)
	$(NYCDB) --drop $* $(NYCDB_OPTS)
	$(NYCDB) --load $* $(NYCDB_OPTS)

# WoW landlord tables, built from the NYCDB tables above. Not part of
# update-watchline: populate-wow-landlords is slow and needs the Geosupport
# container (watchline-geosupport image, linux/amd64, Geosupport 25b).
#   make wow-landlord-tables
PSQL ?= psql
GEOSUPPORT_IMAGE ?= watchline-geosupport:latest
CONTAINER_DB_HOST ?= host.docker.internal
PSQL_CMD = PGPASSWORD=$(DB_PASSWORD) $(PSQL) -h $(DB_HOST) -p $(DB_PORT) -U $(DB_USER) -d $(DB_NAME) -v ON_ERROR_STOP=1

.PHONY: wow-landlord-tables create-wow-landlords populate-wow-landlords create-landlords-with-connections

wow-landlord-tables: create-landlords-with-connections

# Empty wow_landlords table (sql/create_landlords_table.sql).
create-wow-landlords:
	$(PSQL_CMD) -f sql/create_landlords_table.sql

# Standardize each landlord address with Geosupport and insert it into
# wow_landlords. This runs in the container because portfoliograph/standardize.py
# imports python-geosupport, which needs the Geosupport binaries. The container
# reaches Postgres on the host at CONTAINER_DB_HOST. The explicit commit is
# needed because populate_landlords_table doesn't commit by itself.
# One line on purpose: make runs each recipe line in its own shell, so a heredoc
# body would be executed as commands.
populate-wow-landlords: create-wow-landlords
	docker run --rm -e WOW_DB_URL='postgresql://$(DB_USER):$(DB_PASSWORD)@$(CONTAINER_DB_HOST):$(DB_PORT)/$(DB_NAME)' -v "$(CURDIR)":/app -w /app --entrypoint sh $(GEOSUPPORT_IMAGE) -c "pip install -q psycopg2-binary && python -c 'import os, psycopg2; import portfoliograph.standardize as s; c = psycopg2.connect(os.environ[\"WOW_DB_URL\"]); s.populate_landlords_table(c); c.commit()'"

# Build landlords_with_connections (portfoliograph/sql/landlords_with_connections.sql).
# Its SELECT output is discarded.
create-landlords-with-connections: populate-wow-landlords
	$(PSQL_CMD) -q -o /dev/null -f portfoliograph/sql/landlords_with_connections.sql
