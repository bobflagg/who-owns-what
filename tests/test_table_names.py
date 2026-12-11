import re
import sys
from unittest.mock import MagicMock

import pytest

from build_local_tables import RENAMED, main, sql_file, table_names
from portfoliograph.table_names import rename_tables

SQL_FILES = [
    "registrations_with_contacts.sql",
    "create_bldgs_table.sql",
    "create_landlords_table.sql",
    "create_portfolios_table.sql",
    "../portfoliograph/sql/landlords_with_connections.sql",
    "../portfoliograph/sql/update_related_portfolios.sql",
    "../portfoliograph/sql/create_edges_table.sql",
    "../portfoliograph/sql/create_curated_nodes_table.sql",
    "../portfoliograph/sql/create_deed_nodes_table.sql",
]


def test_only_whole_names_are_replaced():
    sql = "SELECT * FROM wow_bldgs, wow_bldgs_temporary"
    assert rename_tables(sql, {"wow_bldgs": "b"}) == (
        "SELECT * FROM b, wow_bldgs_temporary"
    )


@pytest.mark.parametrize("filename", SQL_FILES)
def test_no_original_table_names_remain(filename):
    sql = sql_file(filename, table_names("_x"))
    assert not re.search(r"\b(" + "|".join(RENAMED) + r")\b", sql)


@pytest.mark.parametrize("suffix", ["", "-x", " x", "x; DROP TABLE y"])
def test_unsafe_suffixes_are_rejected(suffix):
    with pytest.raises(ValueError):
        table_names(suffix)


def test_portfolios_can_be_suffixed_separately():
    names = table_names("_local", "_splink")
    assert names["wow_portfolios"] == "wow_portfolios_splink"
    assert names["watchline_portfolios"] == "watchline_portfolios_splink"
    assert names["wow_landlords"] == "wow_landlords_local"
    assert names["landlords_with_connections"] == "landlords_with_connections_local"


def test_empty_portfolios_suffix_is_rejected():
    with pytest.raises(ValueError):
        table_names("_local", "")


def test_existing_landlords_table_can_be_read():
    names = table_names("_local", landlords_table="wow_landlords")
    sql = sql_file("../portfoliograph/sql/landlords_with_connections.sql", names)
    assert "FROM wow_landlords\n" in sql
    assert "CREATE TABLE IF NOT EXISTS landlords_with_connections_local" in sql


@pytest.mark.parametrize("step", ["bldgs", "landlords"])
def test_landlords_table_is_rejected_for_other_steps(step, monkeypatch, capsys):
    argv = ["x", step, "--suffix", "_local", "--landlords-table", "wow_landlords"]
    monkeypatch.setattr(sys, "argv", argv + ["--database-url", "postgres://unused"])
    with pytest.raises(SystemExit):
        main()
    assert "only for the portfolios step" in capsys.readouterr().err


@pytest.mark.parametrize("step", ["bldgs", "landlords"])
def test_no_mask_is_rejected_for_other_steps(step, monkeypatch, capsys):
    argv = ["x", step, "--suffix", "_local", "--no-mask"]
    monkeypatch.setattr(sys, "argv", argv + ["--database-url", "postgres://unused"])
    with pytest.raises(SystemExit):
        main()
    assert "only for these steps" in capsys.readouterr().err


def test_bldgs_table_can_be_named_in_full():
    names = table_names("_local", bldgs_table="wow_bldgs")
    sql = sql_file("create_bldgs_table.sql", names)
    assert "alter table wow_bldgs_temporary rename to wow_bldgs;" in sql
    assert "hpd_registrations_with_contacts_local" in sql


def test_standard_names_can_be_given_in_full():
    names = table_names(
        "_local",
        landlords_table="wow_landlords",
        connections_table="landlords_with_connections",
        portfolios_table="wow_portfolios",
    )
    sql = sql_file("../portfoliograph/sql/update_related_portfolios.sql", names)
    assert "UPDATE wow_portfolios AS x" in sql
    assert names["landlords_with_connections"] == "landlords_with_connections"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"connections_table": "hpd_contacts"},
        {"portfolios_table": "wow_landlords", "landlords_table": "wow_landlords"},
        {"portfolios_table": "wow_portfolios", "portfolios_suffix": "_splink"},
        {"watchline_portfolios_table": "w", "portfolios_suffix": "_splink"},
        {"edges_table": "wow_edges", "watchline_edges_table": "wow_edges"},
    ],
)
def test_conflicting_full_names_are_rejected(kwargs):
    with pytest.raises(ValueError):
        table_names("_local", **kwargs)


@pytest.mark.parametrize("option", ["--connections-table", "--portfolios-table"])
def test_portfolios_options_are_rejected_for_other_steps(option, monkeypatch, capsys):
    argv = ["x", "bldgs", "--suffix", "_local", option, "landlords_with_connections"]
    monkeypatch.setattr(sys, "argv", argv + ["--database-url", "postgres://unused"])
    with pytest.raises(SystemExit):
        main()
    assert f"{option} is only for these steps" in capsys.readouterr().err


@pytest.mark.parametrize(
    "flags, mask, splink, deed",
    [
        ([], True, True, True),
        (["--no-mask"], False, True, True),
        (["--no-splink"], True, False, True),
        (["--no-deed"], True, True, False),
    ],
)
def test_flags_change_only_the_watchline_edges(flags, mask, splink, deed, monkeypatch):
    calls = []

    def fake_populate_edges_table(conn, table, connections_table, **kwargs):
        calls.append((table, kwargs))

    monkeypatch.setattr(
        "portfoliograph.edges.populate_edges_table", fake_populate_edges_table
    )
    monkeypatch.setattr("psycopg2.connect", lambda url: MagicMock())
    monkeypatch.setattr("build_local_tables.existing_tables", lambda conn, tables: [])
    argv = ["x", "edges", "--suffix", "_x", "--database-url", "postgres://unused"]
    monkeypatch.setattr(sys, "argv", argv + flags)
    main()
    assert calls == [
        ("wow_edges_x", {}),
        (
            "watchline_edges_x",
            {
                "mask_addresses": mask,
                "add_splink_edges": splink,
                "curated": None,
                "curated_nodes_table": "watchline_curated_nodes_x",
                "add_deed_edges": deed,
                "deed_nodes_table": "watchline_deed_nodes_x",
            },
        ),
    ]


@pytest.mark.parametrize("flags, roles", [([], []), (["--role", "wow"], ["wow"])])
def test_role_is_set_before_building(flags, roles, monkeypatch):
    calls = []
    monkeypatch.setattr("psycopg2.connect", lambda url: MagicMock())
    monkeypatch.setattr(
        "build_local_tables.set_role", lambda conn, role: calls.append(role)
    )
    monkeypatch.setattr("build_local_tables.existing_tables", lambda conn, tables: [])
    monkeypatch.setattr(
        "build_local_tables.build_edges", lambda *args: calls.append("build")
    )
    argv = ["x", "edges", "--suffix", "_x", "--database-url", "postgres://unused"]
    monkeypatch.setattr(sys, "argv", argv + flags)
    main()
    assert calls == roles + ["build"]
