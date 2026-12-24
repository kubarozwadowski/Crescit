"""Explain measured changes without changing the detector's verdict."""

from __future__ import annotations

from collections import Counter

INDEXED = {"Index Scan", "Index Only Scan", "Bitmap Heap Scan"}


def _access(root):
    """Count executed plan nodes once, regardless of loops or parallel workers."""
    indexed = set()
    sequential = Counter()
    pending = [root]
    while pending:
        node = pending.pop()
        if node.get("Actual Loops") == 0:
            continue
        pending.extend(node.get("Plans", []))
        table = node.get("Relation Name")
        if not table:
            continue
        if node["Node Type"] in INDEXED:
            indexed.add(table)
        elif node["Node Type"] == "Seq Scan":
            sequential[table] += 1
    return indexed, sequential


def _scan_changes(samples):
    plans = {"base": [], "candidate": []}
    for sample in samples:
        plans[sample["side"]].append(_access(sample["explain"]["Plan"]))

    # Require consistent evidence for the affected table across all measured plans.
    tables = {table for _, scans in plans["candidate"] for table in scans}
    for table in sorted(tables):
        before = {(table in indices, scans[table]) for indices, scans in plans["base"]}
        after = {(table in indices, scans[table]) for indices, scans in plans["candidate"]}
        if len(before) != 1 or len(after) != 1:
            continue
        had_index, old = before.pop()
        has_index, new = after.pop()
        if new <= old:
            continue
        if had_index and not has_index and old == 0:
            yield {"rule": "index_access_lost", "relation": table}
        else:
            yield {"rule": "more_seq_scans", "relation": table, "base": old, "candidate": new}


def diagnose(trial, *, temp_writes):
    notes = list(_scan_changes(trial["samples"])) if trial["regression"] else []
    if temp_writes:
        blocks = trial["median_blocks"]
        notes.append(
            {
                "rule": "temp_writes",
                "base": blocks["base"]["Temp Written Blocks"],
                "candidate": blocks["candidate"]["Temp Written Blocks"],
            }
        )
    return notes
