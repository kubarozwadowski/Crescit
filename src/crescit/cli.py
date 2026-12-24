"""Local CLI for running Crescit comparisons."""

from __future__ import annotations

import argparse
import json
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import load_fixture
from .engine import benchmark

EXIT_CODES = {"pass": 0, "warning": 0, "regression": 1, "incomplete": 3, "inconclusive": 3}


def _parser():
    parser = argparse.ArgumentParser(
        prog="crescit", description="Test PostgreSQL queries at scale."
    )
    parser.add_argument("--version", action="version", version=f"crescit {version('crescit')}")
    commands = parser.add_subparsers(dest="command", required=True)
    compare = commands.add_parser(
        "compare",
        help="Benchmark two SELECT queries on the same data.",
        description="Run a trusted local fixture using Docker. Supply both SQL paths to override the manifest.",
    )
    compare.add_argument("base", type=Path, nargs="?", help="original SQL file")
    compare.add_argument("candidate", type=Path, nargs="?", help="modified SQL file")
    compare.add_argument(
        "-c",
        "--config",
        type=Path,
        default=Path("crescit.toml"),
        help="fixture manifest (default: crescit.toml)",
    )
    compare.add_argument(
        "--control", action="store_true", help="also compare the original query to itself"
    )
    compare.add_argument(
        "--json", metavar="PATH", help="save versioned JSON, or use - for JSON on stdout"
    )
    return parser


def _diagnostic(note):
    if note["rule"] == "index_access_lost":
        return (
            f"Index access lost on {note['relation']}. PostgreSQL switched to a sequential scan. "
            "Check for casts or functions on the indexed column."
        )
    if note["rule"] == "more_seq_scans":
        return (
            f"Sequential scans on {note['relation']} increased from {note['base']} "
            f"to {note['candidate']}. Check joins and subqueries for repeated table access."
        )
    return (
        f"Temporary writes increased from {note['base']:,g} to {note['candidate']:,g} blocks. "
        "Check sorts and hash operations for spills to disk."
    )


def _table(report):
    q = report["queries"]
    print(
        f"Crescit   {q['base']} -> {q['candidate']}   |   {report['repetitions']} pairs per scale"
    )
    print()
    print(
        f"{'Rows':>10} {'Base ms':>9} {'New ms':>9} {'Delta ms':>10} {'Hits':>8} {'Reads':>7} {'Temp':>7}  Latency"
    )
    print("-" * 78)
    plans = {}
    for scale in report["scales"]:
        if "changed" not in scale:
            print(f"{scale['rows']:>10,}  Incomplete")
            continue
        trial = scale["changed"]
        times = trial["median_ms"]
        blocks = trial["median_blocks"]
        hits, reads, writes = (
            blocks["candidate"][key] - blocks["base"][key]
            for key in ("Shared Hit Blocks", "Shared Read Blocks", "Temp Written Blocks")
        )
        label = "REGRESSION" if trial["regression"] else "OK"
        if trial["noise_reasons"]:
            label = "NOISY"
        print(
            f"{scale['rows']:>10,} {times['base']:>9.4f} {times['candidate']:>9.4f} "
            f"{trial['delta_ms']:>+10.4f} {hits:>+8g} {reads:>+7g} {writes:>+7g}  {label}"
        )
        if trial["plan_changed"]:
            pair = tuple(" | ".join(trial["plans"][side]) for side in ("base", "candidate"))
            plans.setdefault(pair, []).append(f"{scale['rows']:,}")
    print("Hits, reads and temporary writes show changes in median block counts.")
    for (before, after), sizes in plans.items():
        print(f"\nPlan change at {' / '.join(sizes)} rows")
        print(f"  Base  {before}\n  New   {after}")
    print()
    temp_advice = {}
    for scale in report["scales"]:
        for note in scale.get("diagnostics", []):
            if note["rule"] == "temp_writes":
                temp_advice[scale["rows"]] = _diagnostic(note)
            else:
                print(f"{scale['rows']:,} rows  {_diagnostic(note)}")
        for key in ("changed", "control"):
            trial = scale.get(key)
            if trial and trial["noise_reasons"]:
                reasons = ", ".join(trial["noise_reasons"])
                votes = trial["pairs_over_threshold"]
                print(
                    f"{scale['rows']:,} rows ({key})  {reasons}. {votes}/{report['repetitions']} pairs over threshold."
                )
        check = scale.get("timeout_check")
        if check and check["candidate_timeouts"] < 2:
            print(
                "Timeout unconfirmed  "
                + check.get("reason", f"base recheck {check['base_recheck']}")
            )
    for finding in report["findings"]:
        if finding["rule"] == "candidate_timeout":
            print(
                f"REGRESSION at {finding['rows']:,} rows  Candidate timed out twice. Base completed."
            )
        elif finding["level"] != "regression":
            span = f"{finding['rows']:,}"
            if "from_rows" in finding:
                span = f"{finding['from_rows']:,} -> " + span
            message = finding["rule"].replace("_", " ")
            if finding["rule"] == "temp_writes":
                message = temp_advice.get(finding["rows"], message)
            print(f"{finding['level'].upper()} at {span} rows  {message}")
    if report["control"]:
        controls = [s["control"] for s in report["scales"] if "control" in s]
        quiet = sum(not c["regression"] and not c["noise_reasons"] for c in controls)
        print(
            f"Stable unchanged controls below threshold: {quiet}/{len(report['requested_scales'])}"
        )
    limits = report["thresholds"]
    print(
        f"Latency rule: at least {limits['latency_percent']:g}% and {limits['latency_ms']:g} ms slower"
    )
    completed = len(report["coverage"]["completed"])
    print(
        f"{report['status'].upper()}   {completed}/{len(report['requested_scales'])} scales complete"
        f"   {report['elapsed_seconds']:.2f}s"
    )
    if "error" in report:
        err = report["error"]
        print(f"{err['stage']} ({err['kind']}): {err['message']}", file=sys.stderr)


def _write_json(path: Path, report: dict):
    # Replace the destination only after the entire report was written.
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as folder:
        temporary = Path(folder) / "report.json"
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, allow_nan=False)
            stream.write("\n")
        temporary.replace(path)


def main(argv=None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if (args.base is None) != (args.candidate is None):
        parser.error("provide both BASE and CANDIDATE or use the pair in the manifest")
    queries = (args.base, args.candidate) if args.base else None
    try:
        fixture = load_fixture(args.config, queries=queries)
        output = Path(args.json) if args.json and args.json != "-" else None
        if output:
            inputs = [args.config, *fixture.paths.values()]
            if output.resolve() in (path.resolve() for path in inputs):
                parser.error("the JSON destination would overwrite a fixture input")
            if output.exists() and not output.is_file():
                parser.error("the JSON destination must be a file")
        report = benchmark(fixture, control=args.control)
        if args.json == "-":
            print(json.dumps(report, allow_nan=False))
        else:
            _table(report)
            if output:
                _write_json(output, report)
                print(f"Report saved to {output}")
        return EXIT_CODES[report["status"]]
    except (OSError, ValueError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
