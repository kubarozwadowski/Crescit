"""Run paired measurements and return JSON-compatible results."""

from __future__ import annotations

import subprocess
from dataclasses import asdict
from pathlib import Path
from statistics import median
from time import monotonic

import psycopg
from psycopg import sql

from .config import Fixture, Thresholds, load_fixture
from .database import IMAGE, dataset, postgres, remaining_ms
from .report import finalize

EXPLAIN = "EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) "
SIDES = ("base", "candidate")


def summarize(samples: list[dict], thresholds: Thresholds | None = None) -> dict:
    thresholds = thresholds or Thresholds()
    times = {}
    blocks = {}
    for side in SIDES:
        plans = [s["explain"] for s in samples if s["side"] == side]
        times[side] = median(p["Execution Time"] for p in plans)
        # Root counters already include child nodes.
        blocks[side] = {
            key: median(p["Plan"][key] for p in plans)
            for key in ("Shared Hit Blocks", "Shared Read Blocks", "Temp Written Blocks")
        }
    delta = times["candidate"] - times["base"]
    return {
        "median_ms": times,
        "median_blocks": blocks,
        "delta_ms": delta,
        "regression": delta >= thresholds.latency_ms
        and delta * 100 >= thresholds.latency_percent * times["base"],
        "samples": samples,
    }


def _run_scale(
    reader: psycopg.Connection, fixture: Fixture, deadline: float, control: bool, result: dict
):
    reader.execute(sql.SQL("SET LOCAL statement_timeout = {}").format(fixture.statement_timeout_ms))

    def run(side, query, stage):
        result["stage"] = f"{stage}.{side}"
        remaining_ms(deadline)
        # Binary results force the single-statement extended protocol even when
        # a query has no parameters. Avoid switching to a generic prepared plan.
        return reader.execute(query, fixture.params or None, binary=True, prepare=False)

    queries = {"base": fixture.base, "candidate": fixture.candidate}
    if fixture.expected_rows is not None:
        original = run("base", fixture.base, "verify")
        if original.rowcount != fixture.expected_rows:
            raise ValueError(
                f"Expected {fixture.expected_rows} result rows, got {original.rowcount}"
            )
        candidate = run("candidate", fixture.candidate, "verify")
        if candidate.rowcount != original.rowcount or original.fetchall() != candidate.fetchall():
            raise ValueError("Query results differ in values or order")
        result["result_rows"] = original.rowcount

    def measure(label, pair):
        for side in SIDES:
            run(side, EXPLAIN + pair[side], label + ".warmup")
        samples = []
        for i in range(fixture.repetitions):
            for side in SIDES if i % 2 == 0 else reversed(SIDES):
                plan = run(side, EXPLAIN + pair[side], label + ".measure").fetchone()[0][0]
                samples.append({"side": side, "explain": plan})
        result[label] = summarize(samples, fixture.thresholds)

    measure("changed", queries)
    if control:
        measure("control", dict.fromkeys(SIDES, fixture.base))
    result.pop("stage")


def benchmark(manifest: str | Path | Fixture, *, control: bool = False) -> dict:
    """Run a trusted fixture. Invalid configuration raises before Docker starts.

    Runtime failures stop further scales and return incomplete coverage. Check
    report["complete"] before interpreting the absence of a regression.
    """
    fixture = manifest if isinstance(manifest, Fixture) else load_fixture(manifest)
    start = monotonic()
    deadline = start + fixture.total_timeout_s
    report = {
        "image": IMAGE,
        "queries": {side: fixture.paths[side].name for side in SIDES},
        "thresholds": asdict(fixture.thresholds),
        "params": fixture.params,
        "table": fixture.table,
        "control": control,
        "requested_scales": list(fixture.scales),
        "repetitions": fixture.repetitions,
        "statement_timeout_ms": fixture.statement_timeout_ms,
        "total_timeout_s": fixture.total_timeout_s,
        "scales": [],
        "complete": False,
    }
    stage = "startup"
    current = None
    try:
        with postgres(deadline) as (server, admin):
            report["postgres"], report["shared_buffers"], report["work_mem"] = admin.execute(
                "SELECT current_setting('server_version'), current_setting('shared_buffers'), "
                "current_setting('work_mem')"
            ).fetchone()
            for rows in fixture.scales:
                current = {"rows": rows, "stage": "setup"}
                report["scales"].append(current)
                with dataset(server, admin, fixture, rows, deadline) as (reader, seconds):
                    current["seed_seconds"] = seconds
                    _run_scale(reader, fixture, deadline, control, current)
                remaining_ms(deadline)
            stage = "cleanup"
    except (psycopg.Error, ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        timed_out = (
            isinstance(exc, (TimeoutError, subprocess.TimeoutExpired, psycopg.errors.QueryCanceled))
            or getattr(exc, "sqlstate", None) == "25P04"
        )
        report["error"] = {
            "stage": current.get("stage", "teardown") if current and stage != "cleanup" else stage,
            "rows": current["rows"] if current else None,
            "kind": "timeout" if timed_out or monotonic() >= deadline else type(exc).__name__,
            "message": str(exc),
        }
    else:
        report["complete"] = True
    report["elapsed_seconds"] = monotonic() - start
    return finalize(report)
