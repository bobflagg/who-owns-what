import re
import sys
from unittest.mock import MagicMock

import pytest

from portfoliograph.company_blocklist import load_blocklist
from build_local_tables import RENAMED, main, sql_file, table_names
from portfoliograph.table_names import rename_tables

URLS = [
    "--justfix-database-url",
    "postgres://justfix",
    "--watchline-database-url",
    "postgres://watchline",
]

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
    "../portfoliograph/sql/create_company_nodes_table.sql",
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


@pytest.mark.parametrize("suffix", ["-x", " x", "x; DROP TABLE y"])
def test_unsafe_suffixes_are_rejected(suffix):
    with pytest.raises(ValueError):
        table_names(suffix)


def test_portfolios_can_be_suffixed_separately():
    names = table_names("_local", "_splink")
    assert names["wow_portfolios"] == "wow_portfolios_splink"
    assert names["watchline_portfolios"] == "watchline_portfolios_splink"
    assert names["wow_landlords"] == "wow_landlords_local"
    assert names["landlords_with_connections"] == "landlords_with_connections_local"


def test_standard_names_can_be_given_in_full():
    names = table_names(
        "_local",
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
        {"portfolios_table": "wow_portfolios", "portfolios_suffix": "_splink"},
        {"watchline_portfolios_table": "w", "portfolios_suffix": "_splink"},
        {"edges_table": "wow_edges", "watchline_edges_table": "wow_edges"},
    ],
)
def test_conflicting_full_names_are_rejected(kwargs):
    with pytest.raises(ValueError):
        table_names("_local", **kwargs)


def test_no_suffix_gives_the_standard_names():
    names = table_names()
    assert names == {name: name for name in RENAMED}


@pytest.mark.parametrize(
    "option", ["--portfolios-table", "--watchline-portfolios-table"]
)
def test_portfolios_options_are_rejected_for_the_edges_step(
    option, monkeypatch, capsys
):
    monkeypatch.setattr(sys, "argv", ["x", "edges", option, "p"] + URLS)
    with pytest.raises(SystemExit):
        main()
    assert f"{option} is only for these steps" in capsys.readouterr().err


@pytest.mark.parametrize("step", ["bldgs", "landlords"])
def test_removed_steps_are_rejected(step, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["x", step] + URLS)
    with pytest.raises(SystemExit):
        main()
    assert "invalid choice" in capsys.readouterr().err


@pytest.mark.parametrize(
    "flags, mask, splink, deed, company, blocklist",
    [
        ([], True, True, True, True, load_blocklist()),
        (["--no-mask"], False, True, True, True, load_blocklist()),
        (["--no-splink"], True, False, True, False, load_blocklist()),
        (["--no-deed"], True, True, False, True, load_blocklist()),
        (["--no-company"], True, True, True, False, load_blocklist()),
        (["--no-company-blocklist"], True, True, True, True, frozenset()),
    ],
)
def test_flags_change_only_the_watchline_edges(
    flags, mask, splink, deed, company, blocklist, monkeypatch
):
    calls = []

    def fake_populate_edges_table(conn, table, connections_table, **kwargs):
        calls.append((table, kwargs))

    monkeypatch.setattr(
        "portfoliograph.edges.populate_edges_table", fake_populate_edges_table
    )
    connections = {}

    def connect(url):
        connections[url] = MagicMock()
        return connections[url]

    monkeypatch.setattr("psycopg2.connect", connect)
    monkeypatch.setattr("build_local_tables.existing_tables", lambda conn, tables: [])
    argv = ["x", "edges", "--suffix", "_x"] + URLS
    monkeypatch.setattr(sys, "argv", argv + flags)
    main()
    justfix = connections["postgres://justfix"]
    assert calls == [
        ("wow_edges_x", {}),
        (
            "watchline_edges_x",
            {
                "mask_addresses": mask,
                "add_splink_edges": splink,
                "add_company_edges": company,
                "curated": None,
                "curated_nodes_table": "watchline_curated_nodes_x",
                "add_deed_edges": deed,
                "deed_nodes_table": "watchline_deed_nodes_x",
                "company_nodes_table": "watchline_company_nodes_x",
                "company_blocklist": blocklist,
                "source_conn": justfix,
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
    argv = ["x", "edges", "--suffix", "_x"] + URLS
    monkeypatch.setattr(sys, "argv", argv + flags)
    main()
    assert calls == roles + ["build"]


def test_justfix_is_opened_read_only_and_never_committed(monkeypatch):
    connections = {}

    def connect(url):
        connections[url] = MagicMock()
        return connections[url]

    monkeypatch.setattr("psycopg2.connect", connect)
    monkeypatch.setattr("build_local_tables.existing_tables", lambda conn, tables: [])
    monkeypatch.setattr("build_local_tables.build_edges", lambda *args: None)
    monkeypatch.setattr(sys, "argv", ["x", "edges"] + URLS)
    main()
    justfix = connections["postgres://justfix"]
    justfix.set_session.assert_called_once_with(readonly=True)
    justfix.commit.assert_not_called()
    justfix.close.assert_called_once()


def test_same_database_for_both_is_rejected(monkeypatch, capsys):
    def connect(url):
        raise AssertionError("connected")

    monkeypatch.setattr("psycopg2.connect", connect)
    argv = ["x", "portfolios"]
    for option in ["--justfix-database-url", "--watchline-database-url"]:
        argv += [option, "postgres://same"]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit):
        main()
    assert "must be different" in capsys.readouterr().err


@pytest.mark.parametrize(
    "step, flags, missing",
    [
        ("portfolios", [], "JUSTFIX_DATABASE_URL"),
        ("edges", [], "JUSTFIX_DATABASE_URL"),
        ("edges", ["--no-splink"], "JUSTFIX_DATABASE_URL"),
    ],
)
def test_justfix_url_is_required_when_it_is_read(
    step, flags, missing, monkeypatch, capsys
):
    monkeypatch.delenv("JUSTFIX_DATABASE_URL", raising=False)
    argv = ["x", step, "--watchline-database-url", "postgres://watchline"]
    monkeypatch.setattr(sys, "argv", argv + flags)
    with pytest.raises(SystemExit):
        main()
    assert f"set {missing}" in capsys.readouterr().err


def test_edges_without_deed_or_splink_does_not_connect_to_justfix(monkeypatch):
    urls = []

    def connect(url):
        urls.append(url)
        return MagicMock()

    monkeypatch.setattr("psycopg2.connect", connect)
    monkeypatch.setattr("build_local_tables.existing_tables", lambda conn, tables: [])
    monkeypatch.setattr("build_local_tables.build_edges", lambda *args: None)
    argv = ["x", "edges", "--no-splink", "--no-deed"]
    monkeypatch.setattr(
        sys, "argv", argv + ["--watchline-database-url", "postgres://w"]
    )
    monkeypatch.delenv("JUSTFIX_DATABASE_URL", raising=False)
    main()
    assert urls == ["postgres://w"]


def test_missing_watchline_url_is_rejected(monkeypatch, capsys):
    monkeypatch.delenv("WATCHLINE_DATABASE_URL", raising=False)
    monkeypatch.setattr(sys, "argv", ["x", "edges", "--justfix-database-url", "p://j"])
    with pytest.raises(SystemExit):
        main()
    assert "set WATCHLINE_DATABASE_URL" in capsys.readouterr().err
