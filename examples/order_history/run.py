"""Reproduce the order-history regression and run a negative control."""

import json
import sys
from pathlib import Path

from crescit import benchmark

HERE = Path(__file__).resolve().parent


def main():
    report = benchmark(HERE / "crescit.toml", control=True)
    scales = report["scales"]
    passed = (
        report["complete"]
        and report["status"] == "regression"
        and not scales[0]["changed"]["regression"]
        and scales[-1]["changed"]["regression"]
        and not any(scale["control"]["regression"] for scale in scales)
    )
    report["experiment_passed"] = passed
    path = HERE.parents[1] / "results" / "order_history.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Report saved to {path}")
    if not report["complete"]:
        sys.exit(f"Incomplete experiment: {report['error']}")

    print("    Orders  Trial       Base ms  Candidate ms  Latency rule")
    for scale in scales:
        for label in ("changed", "control"):
            trial = scale[label]
            times = trial["median_ms"]
            status = "regression" if trial["regression"] else "quiet"
            if trial["noise_reasons"]:
                status = "noisy"
            print(
                f"{scale['rows']:>10,}  {label:8}  {times['base']:9.4f}  {times['candidate']:12.4f}  {status}"
            )
    if not passed:
        sys.exit("Expected a quiet small comparison, a large regression and quiet controls.")


if __name__ == "__main__":
    main()
