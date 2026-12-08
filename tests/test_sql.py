from io import StringIO
import json
import multiprocessing
import os
from typing import List
import networkx as nx
from psycopg2.extras import DictCursor
from unittest.mock import patch
import freezegun
import pytest
import dbtool

from portfoliograph.landlord_index import (
    get_corpname_data_for_algolia,
    get_landlord_data_for_algolia,
    dict_hash,
)
from portfoliograph.standardize import (
    RawLandlordRow,
    StandardizedLandlordRow,
    get_raw_landlord_rows,
    populate_landlords_table,
)

from .factories.hpd_contacts import HpdContacts
from .factories.hpd_registrations import HpdRegistrations
from .factories.hpd_complaints import HpdComplaints
from .factories.hpd_complaint_problems import HpdComplaintProblems
from .factories.hpd_complaints_and_problems import HpdComplaintsAndProblems
from .factories.dof_exemptions import DofExemptions
from .factories.dof_exemption_classification_codes import (
    DofExemptionClassificationCodes,
)
from .factories.marshal_evictions_17 import MarshalEvictions17
from .factories.marshal_evictions_18 import MarshalEvictions18
from .factories.marshal_evictions_19 import MarshalEvictions19
from .factories.marshal_evictions_all import MarshalEvictionsAll
from .factories.nycha_bbls_18 import NychaBbls18
from .factories.nycha_bbls_24 import NychaBbls24
from .factories.changes_summary import ChangesSummary
from .factories.hpd_violations import HpdViolations
from .factories.dob_violations import DobViolations
from .factories.ecb_violations import EcbViolations
from .factories.pluto_latest import PlutoLatest
from .factories.real_property_master import RealPropertyMaster
from .factories.real_property_legals import RealPropertyLegals

from portfoliograph.edges import populate_edges_table
from portfoliograph.graph import build_connections_table, build_graph
from portfoliograph.table import (
    iter_portfolio_rows,
    populate_portfolios_table,
    export_portfolios_table_json,
)
from ocaevictions.table import OcaConfig, populate_oca_tables
from . import masktest_tables

# This test suite defines two landlords:
#
# * CLOUD CITY MEGAPROPERTIES is a landlord with
#   three buildings in its portfolio, FUNKY, MONKEY,
#   and SPUNKY. FUNKY is hidden behind an LLC but
#   the association can be inferred from its business
#   address, while SPUNKY has a head officer whose
#   name is spelled slightly differently from MONKEY's.
#
# * THE UNRELATED COMPANIES, L.P. is a landlord with
#   one building, UNRELATED.

FUNKY_BBL = "3000010002"

MONKEY_BBL = "3000040005"

SPUNKY_BBL = "3000040006"

UNRELATED_BBL = "1000010002"

FUNKY_REGISTRATION = HpdRegistrations(
    RegistrationID="1",
    HouseNumber="1",
    StreetName="FUNKY STREET",
    BoroID="3",
    Block="1",
    Lot="2",
)

MONKEY_REGISTRATION = HpdRegistrations(
    RegistrationID="2",
    HouseNumber="2",
    StreetName="MONKEY STREET",
    BoroID="3",
    Block="4",
    Lot="5",
)

SPUNKY_REGISTRATION = HpdRegistrations(
    RegistrationID="4",
    HouseNumber="4",
    StreetName="SPUNKY STREET",
    BoroID="3",
    Block="4",
    Lot="6",
)

UNRELATED_REGISTRATION = HpdRegistrations(
    RegistrationID="3",
    HouseNumber="3",
    StreetName="UNRELATED STREET",
    BoroID="1",
    Block="1",
    Lot="2",
)

FUNKY_CONTACT = HpdContacts(
    RegistrationID="1",
    Type="HeadOfficer",
    FirstName="Lobot",
    LastName="Jones",
    CorporationName="1 FUNKY STREET LLC",
    BusinessHouseNumber="5",
    BusinessStreetName="BESPIN AVE",
    BusinessZip="11231",
)

MONKEY_CONTACT = HpdContacts(
    RegistrationID="2",
    Type="HeadOfficer",
    FirstName="Landlordo",
    LastName="Calrissian",
    CorporationName="CLOUD CITY MEGAPROPERTIES",
    BusinessHouseNumber="5",
    BusinessStreetName="BESPIN AVE",
    BusinessZip="11231",
)

SPUNKY_CONTACT = HpdContacts(
    RegistrationID="4",
    Type="HeadOfficer",
    FirstName="Landlordo",
    LastName="Calrisian",
    CorporationName="4 SPUNKY STREET LLC",
    BusinessHouseNumber="700",
    BusinessStreetName="SUPERSPUNKY AVE",
    BusinessZip="11201",
)

UNRELATED_CONTACT = HpdContacts(
    RegistrationID="3",
    Type="HeadOfficer",
    FirstName="Boop",
    LastName="Jones",
    CorporationName="THE UNRELATED COMPANIES, L.P.",
    BusinessHouseNumber="6",
    BusinessStreetName="UNRELATED AVE",
    BusinessApartment="2FLOOR",
    BusinessZip="11231",
)


class TestOcaTableBuild:
    def test_oca_tables_empty_if_no_creds(self, db, capsys):

        config = OcaConfig(
            sql_pre_files=dbtool.WOW_YML["oca_pre_sql"],
            sql_post_files=dbtool.WOW_YML["oca_post_sql"],
            sql_dir=dbtool.SQL_DIR,
            # Confusingly, we need to say we aren't testing and use the test
            # data directory to properly test that a user can still do a real
            # build even without OCA creds
            data_dir=dbtool.ROOT_DIR / "tests" / "data",
            test_dir=dbtool.ROOT_DIR / "tests" / "data",
            aws_key=None,
            aws_secret=None,
            s3_bucket=None,
            s3_objects=dbtool.WOW_YML["oca_s3_objects"],
            is_testing=False,
        )
        with db.cursor() as cur:
            populate_oca_tables(cur, config)
            captured = capsys.readouterr()
            assert "Leaving tables empty" in captured.out
            cur.execute("select count(*) as rows from oca_addresses_with_bbl")
            r = cur.fetchone()
            cur.execute("drop table oca_evictions_bldgs")
        assert r["rows"] == 0


class TestSQL:
    @pytest.fixture(autouse=True, scope="class")
    def setup_class_fixture(self, db, nycdb_ctx):
        nycdb_ctx.write_csv("pluto_latest.csv", [PlutoLatest()])
        nycdb_ctx.write_csv("hpd_violations.csv", [HpdViolations()])
        nycdb_ctx.write_csv("hpd_complaints.csv", [HpdComplaints()])
        nycdb_ctx.write_csv(
            "hpd_complaints_and_problems.csv", [HpdComplaintsAndProblems()]
        )
        nycdb_ctx.write_csv("dob_violations.csv", [DobViolations()])
        nycdb_ctx.write_csv("ecb_violations.csv", [EcbViolations()])
        nycdb_ctx.write_csv("dof_exemptions.csv", [DofExemptions()])
        nycdb_ctx.write_csv(
            "dof_exemption_classification_codes.csv",
            [DofExemptionClassificationCodes()],
        )
        nycdb_ctx.write_csv("hpd_complaint_problems.csv", [HpdComplaintProblems()])
        nycdb_ctx.write_csv("changes-summary.csv", [ChangesSummary()])
        nycdb_ctx.write_csv("marshal_evictions_17.csv", [MarshalEvictions17()])
        nycdb_ctx.write_csv("marshal_evictions_18.csv", [MarshalEvictions18()])
        nycdb_ctx.write_csv("marshal_evictions_19.csv", [MarshalEvictions19()])
        nycdb_ctx.write_csv("marshal_evictions_all.csv", [MarshalEvictionsAll()])
        nycdb_ctx.write_csv("nycha_bbls_18.csv", [NychaBbls18()])
        nycdb_ctx.write_csv("nycha_bbls_24.csv", [NychaBbls24()])
        nycdb_ctx.write_csv("real_property_master.csv", [RealPropertyMaster()])
        nycdb_ctx.write_csv("real_property_legals.csv", [RealPropertyLegals()])
        nycdb_ctx.write_csv(
            "hpd_registrations.csv",
            [
                FUNKY_REGISTRATION,
                MONKEY_REGISTRATION,
                SPUNKY_REGISTRATION,
                UNRELATED_REGISTRATION,
            ],
        )
        nycdb_ctx.write_csv(
            "hpd_contacts.csv",
            [FUNKY_CONTACT, MONKEY_CONTACT, SPUNKY_CONTACT, UNRELATED_CONTACT],
        )
        nycdb_ctx.build_everything()

    @pytest.fixture(autouse=True)
    def setup_fixture(self, db):
        self.db = db

    def query_one(self, query):
        results = self.query_all(query)
        assert len(results) == 1
        return results[0]

    def query_all(self, query):
        with self.db.cursor() as cur:
            cur.execute(query)
            return cur.fetchall()

    def get_assoc_addrs_from_bbl(self, bbl, expected_bbls=None):
        results = self.query_all(f"SELECT * FROM get_assoc_addrs_from_bbl('{bbl}')")
        results_by_bbl = {}
        for result in results:
            results_by_bbl[result["bbl"]] = result
        if expected_bbls is not None:
            assert set(results_by_bbl.keys()) == set(expected_bbls)
        return results_by_bbl

    def test_oca_addresses_tables_populated(self):
        r = self.query_one(
            f"SELECT * FROM oca_addresses_with_bbl WHERE bbl='1234567890'"
        )
        assert (
            r["indexnumberid"]
            == "000058EF368DF4A687DC20231F9E2AB72D59C718960F15A2C68408D052CD99BF"
        )
        r = self.query_one(
            f"SELECT * FROM oca_evictions_monthly WHERE bbl='1234567890'"
        )
        assert r["evictionfilings"] == 1

    def test_wow_bldgs_is_populated(self):
        r = self.query_one(f"SELECT * FROM wow_bldgs WHERE bbl='{FUNKY_BBL}'")
        assert r["housenumber"] == "1"
        assert r["streetname"] == "FUNKY STREET"
        assert r["businessaddrs"] == ["5 BESPIN AVENUE 11231"]

    def test_get_assoc_addrs_from_bbl_returns_one_building_porfolios(self):
        assert len(self.get_assoc_addrs_from_bbl(UNRELATED_BBL)) == 1

    def test_get_assoc_addrs_from_bbl_returns_empty_set_on_invalid_bbl(self):
        assert len(self.get_assoc_addrs_from_bbl("zzz")) == 0

    def test_get_assoc_addrs_from_bbl_links_buildings_through_businessaddrs_and_names(
        self,
    ):
        self.get_assoc_addrs_from_bbl(
            MONKEY_BBL,
            expected_bbls=[
                # This includes all the buildings in the portfolio because MONKEY shares
                # the same (fuzzy) head officer name as SPUNKY and the exact same address
                # as FUNKY.
                FUNKY_BBL,
                MONKEY_BBL,
                SPUNKY_BBL,
            ],
        )

        self.get_assoc_addrs_from_bbl(
            FUNKY_BBL,
            expected_bbls=[
                # Ideally this should include SPUNKY, but because the head officer of FUNKY is
                # completely unrelated to the head officer of SPUNKY and they also don't
                # share the exact same address, that connection can't be inferred.
                #
                # In other words, get_assoc_addrs_from_bbl() doesn't currently support
                # transitivity: just because MONKEY is associated with FUNKY and
                # MONKEY is associated with SPUNKY does *not* mean that
                # FUNKY is associated with SPUNKY (even though it should be).
                FUNKY_BBL,
                MONKEY_BBL,
            ],
        )

        self.get_assoc_addrs_from_bbl(
            SPUNKY_BBL,
            expected_bbls=[
                # For similar reasons, this should ideally include FUNKY but doesn't.
                SPUNKY_BBL,
                MONKEY_BBL,
            ],
        )

    def test_get_assoc_addrs_from_bbl_has_expected_strucure(self):
        funky = self.get_assoc_addrs_from_bbl(FUNKY_BBL)[FUNKY_BBL]
        assert funky["housenumber"] == "1"
        assert funky["streetname"] == "FUNKY STREET"
        assert funky["businessaddrs"] == ["5 BESPIN AVENUE 11231"]

    def test_hpd_registrations_with_contacts_is_populated(self):
        r = self.query_one(
            f"SELECT * FROM hpd_registrations_with_contacts WHERE bbl='{FUNKY_BBL}'"
        )
        assert r["registrationid"] == 1
        assert r["housenumber"] == "1"
        assert r["streetname"] == "FUNKY STREET"
        assert r["corpnames"] == ["1 FUNKY STREET LLC"]
        assert r["businessaddrs"] == ["5 BESPIN AVENUE 11231"]
        assert r["ownernames"] == [
            {
                "title": "HeadOfficer",
                "value": "Lobot Jones",
            }
        ]
        assert r["allcontacts"] == [
            {
                "title": "HeadOfficer",
                "value": "Lobot Jones",
                "address": {
                    "zip": "11231",
                    "city": "BROKLYN",
                    "state": "NY",
                    "apartment": None,
                    "streetname": "BESPIN AVENUE",
                    "housenumber": "5",
                },
            },
            {
                "title": "Corporation",
                "value": "1 FUNKY STREET LLC",
                "address": {
                    "zip": "11231",
                    "city": "BROKLYN",
                    "state": "NY",
                    "apartment": None,
                    "streetname": "BESPIN AVENUE",
                    "housenumber": "5",
                },
            },
        ]

    @pytest.mark.skipif(
        not os.environ.get("CI"), reason="geosupport is installed locally"
    )
    def test_standardize_with_no_geosuport_works(self):
        def fake_standardize_records(rows: List[RawLandlordRow]):
            def fake_standardize_apt(x):
                return "2 FL" if x == "2FLOOR" else x

            return [
                StandardizedLandlordRow(
                    bbl=row.bbl,
                    registrationid=row.registrationid,
                    name=row.name,
                    bizaddr=f"{row.housenumber} {row.streetname} "
                    + f"{fake_standardize_apt(row.apartment)}, "
                    + f"{row.city} {row.state}",
                    bizhousestreet=f"{row.housenumber} {row.streetname}",
                    bizapt=f"{fake_standardize_apt(row.apartment)}",
                    bizzip=row.zip,
                )
                for row in rows
            ]

        with patch(
            "portfoliograph.standardize.standardize_records_multiprocessing",
            wraps=fake_standardize_records,
        ):
            # This test has side effect from populate_landlords_table
            with self.db.connect() as conn:
                populate_landlords_table(conn)
            r = self.query_one(f"SELECT * FROM wow_landlords where bbl = '1000010002'")
            assert r["bizaddr"] == "6 UNRELATED AVENUE 2 FL, BROKLYN NY"

    @pytest.mark.skipif(
        bool(os.environ.get("CI")), reason="geosupport not installed on CI"
    )
    def test_standardize_with_geosupport_works(self):
        from portfoliograph.standardize import standardize_record

        with self.db.connect() as conn:
            cur = conn.cursor(cursor_factory=DictCursor)
            raw_rows = get_raw_landlord_rows(cur)
        raw_row = list(filter(lambda x: x.bbl == "1000010002", raw_rows))[0]
        assert raw_row.name == "BOOP JONES"

        std_row = standardize_record(raw_row)
        assert std_row.bizaddr == "6 UNRELATED AVENUE 2 FL, BROOKLYN NY"

        with multiprocessing.Pool(processes=multiprocessing.cpu_count()) as pool:
            std_rows = pool.map(standardize_record, raw_rows, 10000)
        std_row = list(filter(lambda x: x.bbl == "1000010002", std_rows))[0]

        assert std_row.bizaddr == "6 UNRELATED AVENUE 2 FL, BROOKLYN NY"

        # This test has side effect from populate_landlords_table
        with self.db.connect() as conn:
            populate_landlords_table(conn)
        r = self.query_one(f"SELECT * FROM wow_landlords where bbl = '1000010002'")
        assert r["bizaddr"] == "6 UNRELATED AVENUE 2 FL, BROOKLYN NY"

    def test_built_graph_works(self):
        with self.db.connect() as conn:
            cur = conn.cursor(cursor_factory=DictCursor)
            with freezegun.freeze_time("2018-01-01"):
                build_connections_table(cur)
                populate_edges_table(conn)
                g = build_graph(cur)
            nodes_data = [node[1] for node in g.nodes(data=True)]
            node_data = list(filter(lambda x: "1000010002" in x["bbls"], nodes_data))[0]
            assert node_data == {
                "bbls": ["1000010002"],
                "bizAddr": (
                    "6 UNRELATED AVENUE 2 FL, BROKLYN NY"
                    if os.environ.get("CI")
                    else "6 UNRELATED AVENUE 2 FL, BROOKLYN NY"
                ),
                "name": "BOOP JONES",
            }

            assert len(list(nx.connected_components(g))) == 3

    def build_edges_tables(self, conn):
        with conn.cursor() as cur:
            build_connections_table(cur)
        populate_edges_table(conn)

    def test_iter_portfolio_rows_works(self):
        with self.db.connect() as conn:
            self.build_edges_tables(conn)
            rows = [row for row in iter_portfolio_rows(conn)]
        row = list(filter(lambda x: "1000010002" in x.bbls, rows))
        assert row[0].landlord_names == ["BOOP JONES"]

    def test_portfolio_graph_works(self):
        # This test has side effect from populate_portfolios_table
        with self.db.connect() as conn:
            with freezegun.freeze_time("2018-01-01"):
                self.build_edges_tables(conn)
                populate_portfolios_table(conn)
        r = self.query_one(
            f"""SELECT landlord_names
                FROM wow_portfolios
                WHERE '{FUNKY_BBL}' = any(bbls)"""
        )
        assert set(r[0]) == {"LANDLORDO CALRISSIAN", "LOBOT JONES"}

    def test_getting_landlord_names_for_algolia_index(self):
        with self.db.connect() as conn:
            with freezegun.freeze_time("2018-01-01"):
                r = get_landlord_data_for_algolia(conn, 20)
                assert len(r) == 4

                # The result is a list of dicts, and each dict includes the ObjectID, which
                # is the hash of the rest of the dict. To simplify the expected data testing
                # we remove all those objectIDs and test those separately first before checking
                # the rest of the contents
                r_hashes = []
                for row in r:
                    r_hashes.append(row.pop("objectID"))
                assert r_hashes[0] == dict_hash(r[0])

                assert {
                    "portfolio_bbl": "1000010002",
                    "landlord_names": "BOOP JONES",
                } in r
                assert {
                    "portfolio_bbl": "3000040006",
                    "landlord_names": "LANDLORDO CALRISIAN",
                } in r
                assert {
                    "portfolio_bbl": "3000010002",
                    "landlord_names": "LOBOT JONES",
                } in r
                assert {
                    "portfolio_bbl": "3000010002",
                    "landlord_names": "LANDLORDO CALRISSIAN",
                } in r

                r2 = get_landlord_data_for_algolia(conn)
                assert len(r2) == 3

                r2_hashes = []
                for row in r2:
                    r2_hashes.append(row.pop("objectID"))
                assert r2_hashes[0] == dict_hash(r2[0])

                assert {
                    "portfolio_bbl": "1000010002",
                    "landlord_names": "BOOP JONES",
                } in r2
                assert {
                    "portfolio_bbl": "3000040006",
                    "landlord_names": "LANDLORDO CALRISIAN",
                } in r2
                assert {
                    "portfolio_bbl": "3000010002",
                    "landlord_names": "LANDLORDO CALRISSIAN, LOBOT JONES",
                } in r2

    def test_getting_corporation_names_for_algolia_index(self):
        with self.db.connect() as conn:
            with freezegun.freeze_time("2018-01-01"):
                r = get_corpname_data_for_algolia(conn)
                assert len(r) == 4

                # The result is a list of dicts, and each dict includes the ObjectID, which
                # is the hash of the rest of the dict. To simplify the expected data testing
                # we remove all those objectIDs and test those separately first before checking
                # the rest of the contents
                r_hashes = []
                for row in r:
                    r_hashes.append(row.pop("objectID"))
                assert r_hashes[0] == dict_hash(r[0])

                assert {
                    "portfolio_bbl": "1000010002",
                    "landlord_names": "THE UNRELATED COMPANIES, L.P.",
                } in r
                assert {
                    "portfolio_bbl": "3000010002",
                    "landlord_names": "1 FUNKY STREET LLC",
                } in r
                assert {
                    "portfolio_bbl": "3000040005",
                    "landlord_names": "CLOUD CITY MEGAPROPERTIES",
                } in r
                assert {
                    "portfolio_bbl": "3000040006",
                    "landlord_names": "4 SPUNKY STREET LLC",
                } in r

    def test_portfolio_graph_json_works(self):
        with self.db.connect() as conn:
            f = StringIO()
            with freezegun.freeze_time("2018-01-01"):
                self.build_edges_tables(conn)
                export_portfolios_table_json(conn, f)

            # Ideally we'd actually do a snapshot test here,
            # but I'm not confident that the ordering of
            # lists will be deterministic, so for now we'll
            # just leave it as a smoke test... -AV
            json.loads(f.getvalue())


# Pairs of rows (name, house and street, apt, zip), one case each.
MASKED_PAIRS = {
    "network": [
        ("ANN ONE", "909 THIRD AVENUE", "11 FL", "10022"),
        ("BOB TWO", "909 THIRD AVENUE", "11 FL", "10022"),
    ],
    # Only the suite is listed, but a missing apt would otherwise match it.
    "network_suite_and_no_apt": [
        ("CAL THREE", "1995 BROADWAY", "201", "00000"),
        ("DEE FOUR", "1995 BROADWAY", "", "00000"),
    ],
    # Listed as "575 FIFTH AVE".
    "mail_drop": [
        ("EVE FIVE", "575 FIFTH AVENUE", "", "10017"),
        ("FAY SIX", "575 FIFTH AVENUE", "", "10017"),
    ],
    # Listed as "7 PENNSYLVANIA PLAZA".
    "penn": [
        ("GUS SEVEN", "7 PENN PLAZA", "1100", "10001"),
        ("HAL EIGHT", "7 PENN PLAZA", "", "10001"),
    ],
    "pennsylvania": [
        ("IDA NINE", "7 PENNSYLVANIA PLAZA", "STE 6", "10001"),
        ("JAN TEN", "7 PENNSYLVANIA PLAZA", "", "10001"),
    ],
}

UNMASKED_PAIRS = {
    "unlisted": [
        ("KIM ELEVEN", "26 DELAVAN STREET", "", "11231"),
        ("LOU TWELVE", "26 DELAVAN STREET", "", "11231"),
    ],
    "mail_drop_in_another_zip": [
        ("MAE THIRTEEN", "575 FIFTH AVENUE", "", "99999"),
        ("NED FOURTEEN", "575 FIFTH AVENUE", "", "99999"),
    ],
}

# The same name at a masked address, so only the name match remains.
NAMESAKES = [
    ("OLA FIFTEEN", "909 THIRD AVENUE", "20 FL", "10022"),
    ("OLA FIFTEEN", "909 THIRD AVENUE", "21 FL", "10022"),
]


class TestAddressMasking:
    PAIRS = {**MASKED_PAIRS, **UNMASKED_PAIRS, "namesakes": NAMESAKES}
    ROWS = [row for pair in PAIRS.values() for row in pair]

    def case_of(self, g, a, b):
        """The case two nodes belong to, or None if they're from different ones."""
        cases = set()
        for node in (a, b):
            [bbl] = g.nodes[node]["bbls"]
            cases.add(list(self.PAIRS)[int(bbl) // 2])
        return cases.pop() if len(cases) == 1 else None

    def build(self, db, table, **kwargs):
        with db.connect() as conn:
            cur = conn.cursor(cursor_factory=DictCursor)
            masktest_tables.create_connections(cur, self.ROWS)
            g = masktest_tables.graph(cur, table, **kwargs)
            conn.rollback()
        return g

    def edges(self, g):
        return sorted(
            (str(self.case_of(g, a, b)), kind) for a, b, kind in g.edges(data="type")
        )

    def test_masked_addresses_do_not_link_landlords(self, db):
        g = self.build(db, masktest_tables.WATCHLINE_EDGES, mask_addresses=True)
        assert len(g.nodes) == len(self.ROWS)
        assert self.edges(g) == sorted(
            [(case, "bizaddr") for case in UNMASKED_PAIRS] + [("namesakes", "name")]
        )

    def test_unmasked_edges_keep_every_address_match(self, db):
        g = self.build(db, masktest_tables.EDGES)
        linked = {self.case_of(g, a, b) for a, b in g.edges}
        assert set(self.PAIRS) <= linked

    def test_name_edge_wins_over_address_edge(self, db):
        rows = [
            ("PAT DOE", "26 DELAVAN STREET", "1", "11231"),
            ("PAT DOE", "26 DELAVAN STREET", "", "11231"),
        ]
        with db.connect() as conn:
            cur = conn.cursor(cursor_factory=DictCursor)
            masktest_tables.create_connections(cur, rows)
            g = masktest_tables.graph(cur, masktest_tables.EDGES)
            cur.execute(f"SELECT edge_type FROM {masktest_tables.EDGES} ORDER BY 1")
            types = [row[0] for row in cur.fetchall()]
            conn.rollback()
        assert types == ["CONNECTED_BY_ADDRESS", "CONNECTED_BY_NAME"]
        [(_, _, data)] = g.edges(data=True)
        assert data["type"] == "name"
        assert type(data["weight"]) is float

    @pytest.mark.parametrize(
        "housestreet, zipcode, city_state, masked",
        [
            # Spellings added to the exported list.
            ("178 WALWORTH STREET", "11205", "BROOKLYN NY", True),
            ("228 PARK AVENUE SOUTH", "10003", "MANHATTAN NY", True),
            # Blank ZIPs are only masked in the listed city.
            ("20 TUCKAHOE ROAD", "", "Y NY", True),
            ("3 WEST MAIN STREET", "", "E NY", True),
            ("3 WEST MAIN STREET", "", "BAY SHORE NY", False),
            ("3 WEST MAIN STREET", "11706", "E NY", False),
        ],
    )
    def test_additions(self, db, housestreet, zipcode, city_state, masked):
        with db.connect() as conn:
            cur = conn.cursor(cursor_factory=DictCursor)
            masktest_tables.create_landlords(
                cur, [("PAT DOE", housestreet, "", zipcode)]
            )
            cur.execute(
                f"UPDATE {masktest_tables.LANDLORDS} SET bizaddr = %s",
                (f"{housestreet}, {city_state}",),
            )
            build_connections_table(
                cur,
                landlords_table=masktest_tables.LANDLORDS,
                connections_table=masktest_tables.CONNECTIONS,
            )
            cur.execute(f"SELECT is_masked FROM {masktest_tables.CONNECTIONS}")
            [(is_masked,)] = cur.fetchall()
            conn.rollback()
        assert is_masked is masked

    def test_nodeids_do_not_depend_on_row_order(self, db):
        def nodeids(conn, rows):
            cur = conn.cursor(cursor_factory=DictCursor)
            masktest_tables.create_connections(cur, rows)
            cur.execute(
                f"SELECT name, bizaddr, nodeid FROM {masktest_tables.CONNECTIONS}"
            )
            result = sorted(tuple(row) for row in cur.fetchall())
            conn.rollback()
            return result

        with db.connect() as conn:
            assert nodeids(conn, self.ROWS) == nodeids(conn, self.ROWS[::-1])
