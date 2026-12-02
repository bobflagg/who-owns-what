"""Run the build SQL against differently named tables."""
import re
from typing import Mapping

# Unquoted Postgres identifiers, within its 63 character limit.
VALID_NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}")


def rename_tables(sql: str, names: Mapping[str, str]) -> str:
    """Replace whole-word table names in `sql`, where `names` maps old to new."""
    if not names:
        return sql
    for new in names.values():
        if not VALID_NAME.fullmatch(new):
            raise ValueError(f"Invalid table name: {new!r}")
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b")
    return pattern.sub(lambda m: names[m.group(1)], sql)
