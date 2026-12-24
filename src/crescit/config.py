"""Load and validate an experiment before allocating a database."""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


@dataclass(frozen=True)
class Thresholds:
    latency_percent: float = 25
    latency_ms: float = 10
    shared_read_percent: float = 50
    shared_read_blocks: float = 100
    temp_write_blocks: float = 100
    growth_factor: float = 1.5
    min_growth_ms: float = 1
    min_growth_blocks: float = 10
    max_mad_percent: float = 20
    min_mad_ms: float = 1

    @classmethod
    def parse(cls, options):
        if not isinstance(options, dict):
            raise TypeError("thresholds must be a table")
        for key, value in options.items():
            if key not in cls.__dataclass_fields__:
                raise ValueError(f"Unknown threshold: {key}")
            if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"thresholds.{key} must be a positive finite number")
        if options.get("growth_factor", cls.growth_factor) <= 1:
            raise ValueError("thresholds.growth_factor must be greater than 1")
        return cls(**options)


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
    thresholds: Thresholds
    paths: dict[str, Path]


def load_fixture(path: str | Path, *, queries: tuple[Path, Path] | None = None) -> Fixture:
    path = Path(path)
    with path.open("rb") as stream:
        config = tomllib.load(stream)

    if queries is not None:
        base, candidate = queries
        config.update(base=str(Path(base).absolute()), candidate=str(Path(candidate).absolute()))
    paths = {}

    def read_sql(key):
        filename = config.pop(key, None)
        if not isinstance(filename, str) or not filename.strip():
            raise ValueError(f"{key} must name a SQL file")
        paths[key] = path.parent / filename
        contents = paths[key].read_text(encoding="utf-8").strip()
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

    if any(isinstance(v, float) and not math.isfinite(v) for v in params.values()):
        raise ValueError("params must be finite")
    fixture = Fixture(
        thresholds=Thresholds.parse(config.pop("thresholds", {})),
        schema=read_sql("schema"),
        seed=read_sql("seed"),
        table=table,
        base=read_sql("base"),
        candidate=read_sql("candidate"),
        paths=paths,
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
