"""A bounded, public review format shared by the two GitHub jobs."""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

MAX_BYTES = 48 * 1024
SIDES = {"base", "candidate"}
BLOCKS = {"Shared Hit Blocks", "Shared Read Blocks", "Temp Written Blocks"}
SKIPS = {
    "unpaired": "New query without a baseline",
    "removed": "Query removed",
    "setup_changed": "Fixture changed. Review the schema, seed and configuration separately.",
    "unsupported": "Unsupported query or fixture. Check the SELECT against the base schema.",
}
STATUS = {
    "regression": "Regression",
    "pass": "No regression detected",
    "inconclusive": "Inconclusive",
    "incomplete": "Incomplete",
    "warning": "Warning",
}
DIAGNOSTICS = {
    "index_access_lost": (
        "Indexed access changed to a sequential scan. Check for casts or functions "
        "on the indexed column."
    ),
    "more_seq_scans": (
        "The plan uses more sequential scans. Check joins and subqueries for repeated table access."
    ),
    "temp_writes": "Temporary writes increased. Check sorts and hash operations for spills to disk.",
}
RULES = {
    "latency_ms": "Regression",
    "candidate_timeout": "Confirmed timeout",
    "noisy_latency": "Noisy timings",
    "control": "Unstable control",
    "shared_reads": "Shared reads",
    "temp_writes": "Temporary writes",
    "latency_ms_growth": "Latency growth",
    "shared_reads_growth": "Read growth",
}


def queries():
    with Path(".github/crescit.toml").open("rb") as file:
        mapping = tomllib.load(file)["queries"]
    for path in mapping:
        if not re.fullmatch(r"[a-zA-Z0-9_./-]{1,180}\.sql", path):
            raise ValueError("Invalid tracked SQL path")
    return mapping


def require(condition):
    if not condition:
        raise ValueError("Invalid Crescit review")


def number(value):
    return type(value) in (int, float) and 0 <= value <= 10**15 and math.isfinite(value)


def validate_scale(item):
    require({"rows", "covered", "findings"} <= item.keys())
    require(
        item.keys() <= {"rows", "covered", "findings", "measurements", "control_ms", "diagnostics"}
    )
    require(type(item["covered"]) is bool)
    rules = item["findings"]
    require(isinstance(rules, list) and len(rules) <= 12 and all(r in RULES for r in rules))
    require(item["covered"] == ("measurements" in item and "control_ms" in item))
    notes = item.get("diagnostics", [])
    require(isinstance(notes, list) and len(notes) == len(set(notes)))
    for code in notes:
        require(code in DIAGNOSTICS and item["covered"])
        require(not {"noisy_latency", "control"}.intersection(rules))
        require(("temp_writes" if code == "temp_writes" else "latency_ms") in rules)
    if "control_ms" in item:
        require(
            item["control_ms"].keys() == SIDES and all(map(number, item["control_ms"].values()))
        )
    if "measurements" in item:
        require(item["measurements"].keys() == SIDES)
        for stats in item["measurements"].values():
            require(stats.keys() == {"ms", "plan", "blocks"} and number(stats["ms"]))
            require(stats["blocks"].keys() == BLOCKS and all(map(number, stats["blocks"].values())))
            require(isinstance(stats["plan"], list) and 1 <= len(stats["plan"]) <= 8)
            for label in stats["plan"]:
                require(re.fullmatch(r"[A-Za-z ]{1,64}", label))


def validate(data, merge_base, head):
    """Never accept Markdown, links or a target PR number from the benchmark."""
    require(len(data.encode()) <= MAX_BYTES)
    try:
        report = json.loads(data)
        require(report.keys() == {"version", "merge_base", "head", "queries"})
        require(type(report["version"]) is int and report["version"] == 1)
        for key, sha in (("merge_base", merge_base), ("head", head)):
            require(re.fullmatch("[0-9a-f]{40}", sha) and report[key] == sha)
        tracked = queries()
        for path, result in report["queries"].items():
            require(path in tracked)
            status = result["status"]
            if status in SKIPS:
                require(result.keys() == {"status"})
                continue
            require(status in STATUS and result.keys() == {"status", "scales"})
            with open(tracked[path], "rb") as file:
                rows = tomllib.load(file)["scales"]
            scales = result["scales"]
            require([s["rows"] for s in scales] == rows)
            for item in scales:
                require(type(item["rows"]) is int)
                validate_scale(item)
            rules = {rule for item in scales for rule in item["findings"]}
            if "candidate_timeout" in rules:
                expected = "regression"
            elif status == "incomplete":  # Includes cleanup failures after full coverage.
                continue
            elif not all(s["covered"] for s in scales):
                expected = "incomplete"
            elif rules & {"control", "noisy_latency"}:
                expected = "inconclusive"
            elif "latency_ms" in rules:
                expected = "regression"
            else:
                expected = "warning" if rules else "pass"
            require(status == expected)
    except (AttributeError, KeyError, TypeError, RecursionError) as exc:
        raise ValueError("Malformed Crescit review") from exc
    return report


def describe(item):
    flags = ", ".join(dict.fromkeys(RULES[r] for r in item["findings"]))
    if not item["covered"]:
        flags = (flags + " · " if flags else "") + "Incomplete"
    prefix = f"| {item['rows']:,} |"
    if "measurements" not in item:
        return f"{prefix} — | — | — | — | {flags} |"
    before, after = (item["measurements"][side] for side in ("base", "candidate"))
    base, candidate = before["ms"], after["ms"]
    delta = candidate - base
    relative = f"{100 * delta / base:+,.1f}%" if base else "n/a"
    plan = ", ".join(before["plan"])
    if before["plan"] != after["plan"]:
        plan += " → " + ", ".join(after["plan"])
    return (
        f"{prefix} {base:.4f} | {candidate:.4f} | {delta:+.4f} ({relative}) |"
        f" {plan} | {flags or 'OK'} |"
    )


def render(report):
    lines = [
        "## Crescit · Advisory SQL review",
        "",
        f"Merge base `{report['merge_base'][:12]}` → PR head `{report['head'][:12]}`",
    ]
    if not report["queries"]:
        lines.extend(["", "No tracked SQL changes remain in this pull request."])
    for path, result in report["queries"].items():
        lines.extend(["", f"### `{path}`", ""])
        status = result["status"]
        if status in SKIPS:
            lines.append(SKIPS[status])
            continue
        scales = result["scales"]
        covered = sum(item["covered"] for item in scales)
        lines.append(f"**{STATUS[status]}** · {covered}/{len(scales)} scales covered")
        affected = next(
            (s for s in scales if {"latency_ms", "candidate_timeout"}.intersection(s["findings"])),
            None,
        )
        if affected:
            lines.append(f" · First regression at **{affected['rows']:,} rows**")
        lines.extend(
            [
                "",
                "Median PostgreSQL execution time in ms",
                "",
                "| Rows | Base | PR | Change | Plan nodes | Finding |",
                "| ---: | ---: | ---: | ---: | --- | --- |",
                *(describe(item) for item in scales),
            ]
        )
        for code, advice in DIAGNOSTICS.items():
            sizes = [f"{s['rows']:,}" for s in scales if code in s.get("diagnostics", [])]
            if sizes:
                lines.extend(["", f"**{' / '.join(sizes)} rows** · {advice}"])
    return "\n".join(lines)
