"""Run Crescit's fixed order-history experiment in a disposable PostgreSQL instance."""

import json
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from time import monotonic, sleep

HERE = Path(__file__).resolve().parent
IMAGE = "postgres:18.6@sha256:e3d24f6906d0760bf4da0dae872415391ededefad23fd471c47dc53b0ddf3c42"
SIZES = (10_000, 100_000, 1_000_000)
PAIRS = 6
EXPLAIN = "EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) "


def docker(*args, stdin=None, timeout=60):
    return subprocess.run(
        ["docker", *args], input=stdin, stdout=subprocess.PIPE,
        text=True, check=True, timeout=timeout,
    ).stdout.strip()


@contextmanager
def database():
    # No published ports, external network, host mounts or persistent database.
    container = docker(
        "run", "--rm", "-d", "--network=none", "--shm-size=256m",
        "-e", "POSTGRES_HOST_AUTH_METHOD=trust", IMAGE, timeout=300,
    )
    try:
        # The temporary server used by the image during setup only uses a socket.
        for _ in range(60):
            try:
                docker("exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "postgres")
                break
            except subprocess.CalledProcessError:
                sleep(0.5)
        else:
            raise RuntimeError("PostgreSQL did not become ready")
        yield container
    finally:
        docker("rm", "-f", container)


def sql(container, statement, **params):
    # NUL-separated records keep multiline EXPLAIN JSON documents intact.
    output = docker(
        "exec", "-i", container, "psql", "-XqAt0", "-U", "postgres",
        "-v", "ON_ERROR_STOP=1", *(f"--set={k}={v}" for k, v in params.items()),
        stdin=statement,
    )
    return output.removesuffix("\0").split("\0") if output else []


def measure(container, base, candidate, params):
    queries = {"base": base, "candidate": candidate}
    order = ["base", "candidate"]
    trials = [
        side for pair in range(PAIRS)
        for side in (order if pair % 2 == 0 else reversed(order))
    ]
    # Discard one warm-up plan per side. Time only execution inside Postgres.
    batch = ["SET ROLE benchmark_reader;", "BEGIN READ ONLY;", "SET LOCAL statement_timeout = '10s';"]
    batch.extend(EXPLAIN + queries[side] for side in order + trials)
    records = sql(container, "\n".join(batch + ["COMMIT;"]), **params)
    if len(records) != 2 + len(trials):
        raise RuntimeError("Incomplete benchmark")
    samples = [
        {"side": side, "explain": json.loads(plan)[0]}
        for side, plan in zip(trials, records[2:])
    ]
    times = {
        side: [s["explain"]["Execution Time"] for s in samples if s["side"] == side]
        for side in order
    }
    medians = {side: median(values) for side, values in times.items()}
    delta = medians["candidate"] - medians["base"]
    return {
        "median_ms": medians,
        "delta_ms": delta,
        "regression": delta >= 10 and delta >= 0.25 * medians["base"],
        "samples": samples,
    }


def run_scale(container, rows, params):
    base = (HERE / "base.sql").read_text()
    changed = (HERE / "changed.sql").read_text()
    start = monotonic()
    sql(container, (HERE / "seed.sql").read_text(), rows=rows, **params)
    seed_seconds = monotonic() - start
    if sql(container, "SELECT count(*) FROM orders;") != [str(rows)]:
        raise RuntimeError(f"Unexpected dataset size at {rows:,} orders")

    original = sql(container, base, **params)
    if len(original) != 10 or original != sql(container, changed, **params):
        raise RuntimeError(f"Expected the same ten ordered results at {rows:,} orders")

    result = {"rows": rows, "result_rows": len(original), "seed_seconds": seed_seconds}
    for label, query in [("changed", changed), ("control", base)]:
        result[label] = trial = measure(container, base, query, params)
        times = trial["median_ms"]
        status = "regression" if trial["regression"] else "quiet"
        print(f"{rows:>10,}  {label:8}  {times['base']:9.4f}  {times['candidate']:12.4f}  {status}")
    return result


def main():
    start = monotonic()
    params = json.loads((HERE / "params.json").read_text())
    with database() as container:
        sql(container, (HERE / "schema.sql").read_text())
        version, buffers, work_mem = sql(container, "SHOW server_version; SHOW shared_buffers; SHOW work_mem;")
        print("    Orders  Trial       Base ms  Candidate ms  Latency rule")
        scales = [run_scale(container, rows, params) for rows in SIZES]

    passed = (
        not scales[0]["changed"]["regression"]
        and scales[-1]["changed"]["regression"]
        and not any(scale["control"]["regression"] for scale in scales)
    )
    report = {
        "image": IMAGE, "postgres": version, "shared_buffers": buffers, "work_mem": work_mem,
        "params": params, "scales": scales, "elapsed_seconds": monotonic() - start,
        "experiment_passed": passed,
    }
    path = HERE.parents[1] / "results" / "order_history.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Report saved to {path}")
    if not passed:
        sys.exit("Expected a quiet small comparison, a large regression and quiet controls.")


if __name__ == "__main__":
    main()
