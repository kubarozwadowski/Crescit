"""Run paired calibration experiments. Raw reports stay under results/calibration/."""

import json
from pathlib import Path
from statistics import median

from crescit import benchmark
from crescit.config import load_fixture

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/order_history"
OUTPUT = ROOT / "results/calibration"
RUNS = 10


def save(name, data):
    (OUTPUT / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def evaluate(reports, *, faster):
    quiet = false_alerts = expected = incomplete = inconclusive = 0
    deltas = []
    for report in reports:
        controls = [scale["control"] for scale in report["scales"] if "control" in scale]
        if any(c["regression"] for c in controls):
            false_alerts += 1
        elif len(controls) == len(report["requested_scales"]) and not any(
            c["noise_reasons"] for c in controls
        ):
            quiet += 1

        if not report["complete"]:
            incomplete += 1
            continue
        trials = [s["changed"] for s in report["scales"]]
        delta = trials[-1]["delta_ms"]
        deltas.append(delta)
        if report["status"] == "inconclusive":
            inconclusive += 1
        elif faster:
            expected += int(report["status"] == "pass" and delta < 0)
        else:
            flags = [t["regression"] for t in trials]
            expected += int(flags[-1] and not any(flags[:-1]))

    return {
        "runs": len(reports),
        "quiet_controls": quiet,
        "false_alerts": false_alerts,
        "expected_results": expected,
        "incomplete": incomplete,
        "inconclusive": inconclusive,
        "largest_scale_median_delta_ms": median(deltas) if deltas else None,
    }


def save_timings(reports):
    """Keep only ordered query timings for deterministic offline tests."""
    records = []
    for name, runs in reports.items():
        for index, report in enumerate(runs, start=1):
            for scale in report["scales"]:
                for label in ("changed", "control"):
                    if label not in scale:
                        continue
                    sample = {
                        "run": f"{name}-{index:02}",
                        "case": name if label == "changed" else "control",
                        "rows": scale["rows"],
                    }
                    for side in ("base", "candidate"):
                        sample[side] = [
                            s["explain"]["Execution Time"]
                            for s in scale[label]["samples"]
                            if s["side"] == side
                        ]
                    records.append(json.dumps(sample))
    (OUTPUT / "order_history_ms.json").write_text(
        "[\n  " + ",\n  ".join(records) + "\n]\n", encoding="utf-8"
    )


def main():
    OUTPUT.mkdir(exist_ok=True, parents=True)
    manifest = EXAMPLE / "crescit.toml"
    fixtures = {
        "slower": load_fixture(manifest),
        "faster": load_fixture(manifest, queries=(EXAMPLE / "changed.sql", EXAMPLE / "base.sql")),
    }
    # The forward control repeats the indexed lookup. The reverse control repeats
    # the sequential scan, where timing variation is large enough to matter.
    reports = {name: [] for name in fixtures}
    for index in range(1, RUNS + 1):
        for name, fixture in fixtures.items():
            report = benchmark(fixture, control=True)
            save(f"{name}-{index:02}", report)
            reports[name].append(report)
            print(f"Run {index:2}/{RUNS}  {name}  {report['status']}", flush=True)
            if not report["complete"]:
                print(report["error"], flush=True)

    summary = {name: evaluate(runs, faster=name == "faster") for name, runs in reports.items()}
    summary["passed"] = (
        all(s["quiet_controls"] == RUNS and not s["incomplete"] for s in summary.values())
        and summary["slower"]["expected_results"] >= 9
        and summary["faster"]["expected_results"] == RUNS
    )
    save_timings(reports)
    save("summary", summary)
    print(json.dumps(summary, indent=2))
    if not summary["passed"]:
        raise SystemExit("Calibration missed a target. Inspect results/calibration/.")


if __name__ == "__main__":
    main()
