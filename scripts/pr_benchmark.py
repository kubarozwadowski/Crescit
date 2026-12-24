"""Benchmark tracked Git blobs without checking out or importing the PR."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from crescit import benchmark
from crescit.config import load_fixture

from .pr_report import queries, render, validate

MAX_SQL = 128 * 1024


def git(*args):
    return subprocess.check_output(["git", "--literal-pathspecs", *args])


def query(revision, path):
    entry = git("ls-tree", revision, "--", path)
    if not entry:
        return None
    mode, kind, oid = entry.split(b"\t", 1)[0].decode().split()
    if mode not in {"100644", "100755"} or kind != "blob":
        raise ValueError("Expected a regular SQL file")
    if int(git("cat-file", "-s", oid)) > MAX_SQL:
        raise ValueError("SQL file too large")
    sql = git("cat-file", "blob", oid).decode("utf-8").strip()
    # PostgreSQL enforces one statement via the engine's extended protocol.
    if "\0" in sql or not re.match(r"SELECT\b", sql, re.IGNORECASE | re.ASCII):
        raise ValueError("Expected a SELECT")
    return sql


def changed(before, after, *paths):
    return bool(git("diff", "--no-ext-diff", "--name-only", "-z", before, after, "--", *paths))


def plan_types(trial, side):
    # Never serialize plan expressions, identifiers, SQL, or server messages.
    nodes = []
    for sample in trial["samples"]:
        if sample["side"] == side:
            nodes.append(sample["explain"]["Plan"])
    labels = []
    while nodes and len(labels) < 8:
        node = nodes.pop()
        label = ("Parallel " if node.get("Parallel Aware") else "") + node["Node Type"]
        if label not in labels:
            labels.append(label)
        nodes.extend(node.get("Plans", []))
    return labels


def public_result(report):
    scales = []
    for rows in report["requested_scales"]:
        scale = next((s for s in report["scales"] if s["rows"] == rows), {})
        item = {
            "rows": rows,
            "covered": rows in report["coverage"]["completed"],
            "findings": [f["rule"] for f in report["findings"] if f["rows"] == rows],
        }
        if "changed" in scale:
            trial = scale["changed"]
            # Share only rule names. Relation names stay in the local report.
            item["diagnostics"] = sorted({d["rule"] for d in scale.get("diagnostics", [])})
            item["measurements"] = {
                side: {
                    "ms": trial["median_ms"][side],
                    "plan": plan_types(trial, side),
                    "blocks": trial["median_blocks"][side],
                }
                for side in ("base", "candidate")
            }
        if "control" in scale:
            item["control_ms"] = scale["control"]["median_ms"]
        scales.append(item)
    return {"status": report["status"], "scales": scales}


def compare(path, manifest, merge_base, head):
    original = query(merge_base, path)
    candidate = query(head, path)
    if candidate is None:
        return {"status": "removed"}
    if original is None:
        return {"status": "unpaired"}

    # Override both query paths. A manifest can also be used by the local CLI.
    with TemporaryDirectory() as directory:
        before, after = (Path(directory) / name for name in ("base.sql", "head.sql"))
        before.write_text(original, encoding="utf-8")
        after.write_text(candidate, encoding="utf-8")
        fixture = load_fixture(manifest, queries=(before, after))
    setup = [manifest, *(fixture.paths[k].as_posix() for k in ("schema", "seed"))]
    if changed(merge_base, head, *setup) or changed(merge_base, "HEAD", *setup):
        return {"status": "setup_changed"}
    result = benchmark(fixture, control=True)
    if result.get("error", {}).get("kind") in {
        "UndefinedTable",
        "UndefinedColumn",
        "UndefinedFunction",
        "SyntaxError",
        "ReadOnlySqlTransaction",
    } and not any("changed" in scale for scale in result["scales"]):
        return {"status": "unsupported"}
    return public_result(result)


def review(merge_base, head):
    results = {}
    for path, manifest in queries().items():
        if not changed(merge_base, head, path):
            continue
        try:
            results[path] = compare(path, manifest, merge_base, head)
        except (OSError, ValueError, TypeError, subprocess.CalledProcessError):
            results[path] = {"status": "unsupported"}
    return {"version": 1, "merge_base": merge_base, "head": head, "queries": results}


def main():
    base, head = os.environ["MERGE_BASE"], os.environ["PR_HEAD"]
    report = review(base, head)
    data = json.dumps(report, allow_nan=False, separators=(",", ":"))
    validate(data, base, head)
    Path("crescit-review.json").write_text(data + "\n", encoding="utf-8")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print(render(report), file=summary)
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print("report=" + data, file=output)


if __name__ == "__main__":
    main()
