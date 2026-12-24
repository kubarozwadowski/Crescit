"""Build the same versioned report for the Python API and the CLI."""

from __future__ import annotations

SIDES = ("base", "candidate")
READS = "Shared Read Blocks"
WRITES = "Temp Written Blocks"


def _plan(node: dict) -> str:
    """Retain the plan structure while ignoring variable costs and timings."""
    label = node["Node Type"]
    if node.get("Parallel Aware"):
        label = "Parallel " + label
    if node.get("Join Type"):
        label += " " + node["Join Type"]
    if node.get("Index Name"):
        label += " using " + node["Index Name"]
    if node.get("Relation Name"):
        label += " on " + node["Relation Name"]
    children = [_plan(child) for child in node.get("Plans", [])]
    if children:
        label += " (" + ", ".join(children) + ")"
    return label


def _describe_trial(trial: dict) -> None:
    # A scale can have more than one plan per side. Show each observed structure.
    plans = {side: set() for side in SIDES}
    for sample in trial["samples"]:
        plans[sample["side"]].add(_plan(sample["explain"]["Plan"]))
    trial["plans"] = {side: sorted(values) for side, values in plans.items()}
    trial["plan_changed"] = plans["base"] != plans["candidate"]


def _values(scale, metric):
    trial = scale["changed"]
    if metric == "latency_ms":
        return trial["median_ms"]
    return {side: trial["median_blocks"][side][READS] for side in SIDES}


def _growth(scales: list, thresholds: dict):
    pairs = list(zip(scales, scales[1:]))
    if len(scales) > 2:
        pairs.append((scales[0], scales[-1]))
    for small, large in pairs:
        for metric, minimum in (
            ("latency_ms", "min_growth_ms"),
            ("shared_reads", "min_growth_blocks"),
        ):
            start, end = _values(small, metric), _values(large, metric)
            item = {"from_rows": small["rows"], "rows": large["rows"], "metric": metric}
            if min(*start.values(), *end.values()) < thresholds[minimum]:
                yield {**item, "suppressed": f"below {minimum}"}
                continue
            base = end["base"] / start["base"]
            candidate = end["candidate"] / start["candidate"]
            yield {**item, "base": base, "candidate": candidate, "ratio": candidate / base}


def finalize(report: dict) -> dict:
    """Keep confirmed findings visible even when a later trial fails."""
    thresholds = report["thresholds"]
    measured = [s for s in report["scales"] if "changed" in s]
    covered = [s["rows"] for s in measured if not report["control"] or "control" in s]
    report["schema_version"] = 1
    report["coverage"] = {
        "completed": covered,
        "missing": [n for n in report["requested_scales"] if n not in covered],
    }
    findings = []
    for scale in measured:
        rows = scale["rows"]
        trial = scale["changed"]
        _describe_trial(trial)
        if trial["regression"]:
            findings.append({"rows": rows, "level": "regression", "rule": "latency_ms"})
        base, candidate = (trial["median_blocks"][s] for s in SIDES)
        reads = candidate[READS] - base[READS]
        if (
            reads >= thresholds["shared_read_blocks"]
            and reads * 100 >= thresholds["shared_read_percent"] * base[READS]
        ):
            findings.append({"rows": rows, "level": "warning", "rule": "shared_reads"})
        if candidate[WRITES] - base[WRITES] >= thresholds["temp_write_blocks"]:
            findings.append({"rows": rows, "level": "warning", "rule": "temp_writes"})
        if "control" in scale:
            _describe_trial(scale["control"])
            if scale["control"]["regression"]:
                findings.append({"rows": rows, "level": "inconclusive", "rule": "control"})

    report["growth"] = list(_growth(measured, thresholds))
    for item in report["growth"]:
        if item.get("ratio", 0) >= thresholds["growth_factor"]:
            findings.append(
                {
                    "rows": item["rows"],
                    "from_rows": item["from_rows"],
                    "level": "warning",
                    "rule": item["metric"] + "_growth",
                }
            )

    report["findings"] = findings
    levels = {f["level"] for f in findings}
    if not report["complete"] or report["coverage"]["missing"]:
        report["status"] = "incomplete"
    elif "inconclusive" in levels:
        report["status"] = "inconclusive"
    elif "regression" in levels:
        report["status"] = "regression"
    elif "warning" in levels:
        report["status"] = "warning"
    else:
        report["status"] = "pass"
    return report
