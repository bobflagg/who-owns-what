import pytest

from portfoliograph.company_blocklist import BLOCKLIST_PATH, load_blocklist


def test_the_shipped_list_loads_with_a_reason_for_each():
    names = load_blocklist(BLOCKLIST_PATH)
    assert "FAY SERVICING LLC" in names
    assert all(name == " ".join(name.upper().split()) for name in names)


def test_names_are_normalized(tmp_path):
    path = tmp_path / "list.csv"
    path.write_text("corporation,reason\n  fay  servicing llc ,servicer\n")
    assert load_blocklist(path) == {"FAY SERVICING LLC"}


@pytest.mark.parametrize(
    "text, message",
    [
        ("corporation,reason\nFAY,\n", "needs a reason"),
        ("corporation,reason\n,why\n", "no corporation"),
        ("name,why\nFAY,x\n", "columns must include"),
    ],
)
def test_bad_files_are_rejected(tmp_path, text, message):
    path = tmp_path / "list.csv"
    path.write_text(text)
    with pytest.raises(ValueError, match=message):
        load_blocklist(path)
