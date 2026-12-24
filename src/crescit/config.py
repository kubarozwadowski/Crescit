"""Load and validate an experiment before allocating a database."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


@dataclass(frozen=True)
class Fixture:
    schema: str
    seed: str
    table: str
    base: str
    candidate: str
    params: dict
    scales: tuple[int, ...]
    repetitions: int
    statement_timeout_ms: int
    total_timeout_s: int
    expected_rows: int | None


def load_fixture(path: str | Path) -> Fixture:
    path = Path(path)
    with path.open("rb") as stream:
        config = tomllib.load(stream)

    def read_sql(key):
        filename = config.pop(key, None)
        if not isinstance(filename, str) or not filename.strip():
            raise ValueError(f"{key} must name a SQL file")
        contents = (path.parent / filename).read_text(encoding="utf-8").strip()
        if not contents:
            raise ValueError(f"{filename} is empty")
        return contents

    def integer(key, default, minimum=1):
        value = config.pop(key, default)
        if type(value) is not int or not minimum <= value <= 2_147_483_647:
            raise ValueError(f"{key} must be an integer >= {minimum} within int32 range")
        return value

    table = config.pop("table", None)
    if not isinstance(table, str) or not table.strip():
        raise ValueError("table must identify the public table whose rows define the scale")
    scales = config.pop("scales", None)
    if (
        not isinstance(scales, list)
        or not scales
        or any(type(n) is not int or n < 1 for n in scales)
        or sorted(set(scales)) != scales
    ):
        raise ValueError("scales must be strictly increasing positive integers")
    params = config.pop("params", {})
    if not isinstance(params, dict) or "rows" in params:
        raise ValueError("params must be a table, with 'rows' reserved for the seed script")
    if any(not isinstance(value, (int, float, str, bool)) for value in params.values()):
        raise ValueError("params must contain only numbers, strings and booleans")

    fixture = Fixture(
        schema=read_sql("schema"),
        seed=read_sql("seed"),
        table=table,
        base=read_sql("base"),
        candidate=read_sql("candidate"),
        params=params,
        scales=tuple(scales),
        repetitions=integer("repetitions", 6),
        statement_timeout_ms=integer("statement_timeout_ms", 10_000),
        total_timeout_s=integer("total_timeout_s", 120),
        expected_rows=integer("expected_rows", None, 0) if "expected_rows" in config else None,
    )
    if config:
        raise ValueError(f"Unknown manifest options: {', '.join(config)}")
    return fixture
