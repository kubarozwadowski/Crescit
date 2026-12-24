# Crescit reference

## Configuration

Copy [examples/tickets](https://github.com/kubarozwadowski/Crescit/tree/main/examples/tickets) and edit the SQL files and manifest. Paths resolve relative to `crescit.toml`. Use trusted local files and synthetic parameters. The schema and seed run with database administrator privileges, and reports can contain parameter values and query details.

```toml
schema = "schema.sql"
seed = "seed.sql"
table = "tickets"
base = "base.sql"
candidate = "changed.sql"
scales = [500, 5_000]
repetitions = 3
statement_timeout_ms = 2000
total_timeout_s = 60
expected_rows = 1

[params]
team = "O'Reilly"
priority = 2
```

- Create tables in the `public` schema. Crescit runs the seed script once per fresh database, updates planner statistics and checks that `table` has exactly the requested number of rows.
- Use Psycopg placeholders such as `%(team)s` without SQL quotes. The seed also receives `%(rows)s`. Use `%%` for a literal percent in a parameterized script. See the [seed](https://github.com/kubarozwadowski/Crescit/blob/main/examples/tickets/seed.sql) and [base query](https://github.com/kubarozwadowski/Crescit/blob/main/examples/tickets/base.sql).
- Supply one read-only `SELECT` per query file. Both run as a dedicated reader against the same dataset. For small, deterministically ordered results, set `expected_rows` to check the count and compare returned values before timing. Omit it to skip fetching results.
- Choose strictly increasing positive row counts. Each side gets one warm-up followed by `repetitions` timed executions (default 6), alternating which side goes first.
- `statement_timeout_ms` limits individual query executions (default 10,000). `total_timeout_s` budgets startup, setup and trials (default 120). Allow extra time for container cleanup.

### File paths

From a directory containing `crescit.toml`, run `crescit compare`. You can also pass two SQL paths to override the configured pair. Command-line paths are relative to your working directory. Manifest paths are relative to the manifest.

```sh
crescit compare examples/order_history/base.sql examples/order_history/changed.sql \
  -c examples/order_history/crescit.toml --json results/compare.json

crescit compare -c examples/tickets/crescit.toml
crescit compare --help
```

### Optional thresholds

Add this table to the manifest to override any defaults. Latency must cross both limits. Shared reads must also cross both of their limits. Shared reads, temporary writes and growth generate advisory warnings. A growth ratio is the candidate's growth factor divided by the base query's growth factor.

```toml
[thresholds]
latency_percent = 25
latency_ms = 10
shared_read_percent = 50
shared_read_blocks = 100
temp_write_blocks = 100
growth_factor = 1.5
min_growth_ms = 1
min_growth_blocks = 10
max_mad_percent = 20
min_mad_ms = 1
```

## Reports and exit codes

The table shows median execution times and changes in shared hits, shared reads and temporary writes. Plan differences help explain a result. A different scan or join alone cannot trigger a regression.

| Exit | Meaning |
| ---: | --- |
| 0 | Completed with no latency regression. Review any advisory warnings. |
| 1 | A stable latency regression or a confirmed candidate timeout. |
| 2 | Invalid arguments, manifest, input files or report destination. |
| 3 | Inconclusive timings, a failed control or an incomplete run without a confirmed timeout. |

### JSON report

`--json PATH` saves a report alongside the terminal output. Use `--json -` for JSON alone on standard output. Reports use `schema_version = 1`. Inspect `status`, `coverage.completed`, `coverage.missing` and `findings` first. Even an incomplete run can contain confirmed findings from earlier scales. Configuration errors occur before a report exists.

Each entry in `scales` contains the target row count. A measured `changed` trial contains medians, observed plan structures and ordered samples with the original PostgreSQL JSON plans. Optional `control` trials have the same shape. `growth` compares adjacent scales and the smallest with the largest. Each suppressed ratio gives a reason, such as tiny or unstable measurements.

### Diagnostics

Crescit uses the plans and counters from the timed runs to suggest what to inspect. These hints leave the verdict and exit code unchanged. A plan change alone does not show what caused a slowdown.

| Diagnostic | Evidence at one dataset size | What to inspect |
| --- | --- | --- |
| `index_access_lost` | A latency regression coincides with a switch from indexed access to sequential access on the same table. | Look for casts or functions on the indexed column. Check whether the parameter can use the column's type. |
| `more_seq_scans` | A latency regression coincides with additional sequential scan nodes for a table. | Check joins and subqueries for repeated access. |
| `temp_writes` | The increase in median temporary blocks written reaches the configured warning threshold, 100 by default. | Inspect sorts and hashes for spills to disk. |

Scan hints require consistent access patterns across samples on each side. Crescit counts executed scan nodes, skipping unused branches. A parallel scan counts once. Extra loops through a single node do not count as new scans. When an index switch explains the extra scan, Crescit shows only the more specific hint. Temporary writes use the root plan counters and can trigger advice without a latency regression.

Look for `diagnostics` on each measured scale in the local JSON. Noisy comparisons and failed or missing requested controls suppress hints at that size. The GitHub report shares only diagnostic codes and renders a fixed suggestion for each. Table and index names stay local.

### Reading a noisy result

A second check compares the median verdict with individual pairs. With the default six repetitions, at least four pairs must agree with that verdict. For example, if three pairs exceed both latency limits and three fall short, Crescit reports **inconclusive** even when the median crosses the limits.

Crescit also measures each query's median absolute deviation (MAD), the median distance of its timings from their median. A run is noisy if either side's MAD reaches 1 ms **and** exceeds 20% of its median by default. The absolute floor prevents tiny differences on fast queries from dominating the decision. Inspect `mad_ms`, `pairs_over_threshold` and `noise_reasons` on the trial. These are practical checks for inconsistent samples. They do not provide statistical confidence bounds. Run multiple pairs to make them useful.

A noisy trial or failed unchanged control returns exit code 3. The report keeps findings at other scales. Growth checks skip unstable timings and read counts. For reads the relative MAD limit applies after the minimum block count check.

### Timeouts and coverage

On a candidate statement timeout, Crescit rechecks the base and retries the candidate once on the same data when the remaining budget permits. If the base completes and the candidate times out again, the report records a `candidate_timeout` regression and the CLI exits 1. A transient timeout, failed baseline or insufficient budget leaves the run incomplete (exit 3). The run stops at the affected scale in either case.

A confirmed timeout can have `status = "regression"` and `complete = false` together. Inspect the scale's `timeout_check` and the report's `coverage.missing` to see exactly what was observed. No latency is invented for a timed-out query.

## Python API

The [tickets example](https://github.com/kubarozwadowski/Crescit/blob/main/examples/tickets/crescit.toml) compares two ways to count tickets across a pair of related tables. It uses a string and an integer parameter, two scales and three repetitions per side.

```python
from crescit import benchmark

report = benchmark("examples/tickets/crescit.toml")
if not report["complete"] or report["status"] == "inconclusive":
    raise RuntimeError(report.get("error", report["findings"]))

for scale in report["scales"]:
    trial = scale["changed"]
    print(scale["rows"], trial["median_ms"], trial["regression"])
```

Pass `control=True` to also benchmark the base query against itself on each dataset. The report includes raw plans in execution order, PostgreSQL settings, seed durations, median block counts and latency findings. A complete report can contain regressions. A timeout, SQL error or row mismatch stops the run with `complete=False`, an error identifying the stage and any previously completed measurements. Invalid manifest options and missing files raise before Docker starts.

## GitHub pull request reviews

The [review workflow](../.github/workflows/review.yml) runs in this repository. To track a query, add a repository-relative path and fixture to [the query map](../.github/crescit.toml) on the target branch before changing the SQL.

```toml
[queries]
"queries/orders.sql" = "benchmarks/orders/crescit.toml"
```

Use one read-only `SELECT` per file, starting with `SELECT`, up to 128 KiB. Both versions use the same synthetic parameters. The workflow reads the file from the PR merge base and head, overriding the fixture's local `base` and `candidate`. It also compares the baseline with itself at each size to check for noise.

- **Results** appear in the Actions summary and a 14-day JSON artifact. The report includes commit IDs, medians, control timings, block counts, plan node types and findings. It omits SQL, parameter values, full plans and database error messages.
- **Comments** update in place on same-repository PRs. Forks and runs without write permission use the summary and artifact. Reverting the last tracked change clears the old finding on the next run. Check the head commit in the comment before relying on it.
- **Scope** excludes migrations and rename detection. A new tracked file without a baseline is unpaired. If the fixture, schema or seed changed since the merge base, review that change separately. An incomplete run can still show a regression at an earlier scale.
- **Isolation** uses a read-only benchmark job with a disposable PostgreSQL container. Only the target branch supplies Python code and setup files. The separate publishing job validates the bounded report and checks the live PR before writing. Use synthetic data and GitHub-hosted runners.

Findings are advisory while we measure variability on hosted runners. A green workflow means the review ran successfully. Read the report for the SQL verdict.

## Contributor guide

Run these commands from a checkout of the repository with Docker running.

```sh
python -m pip install -e '.[dev]'
python -m pytest -m 'not docker'  # unit tests only
python -m pytest                 # includes Docker integration tests
ruff check .
```

### Order history self-test

Run `python examples/order_history/run.py` to verify that Crescit catches the intended slowdown. The script succeeds when the smallest comparison stays below the threshold, the largest crosses it and all unchanged controls stay quiet. The equivalent CLI comparison returns exit code 1 for that regression.

The [original order query](https://github.com/kubarozwadowski/Crescit/blob/main/examples/order_history/base.sql) compares an indexed integer customer ID with an integer. The [changed query](https://github.com/kubarozwadowski/Crescit/blob/main/examples/order_history/changed.sql) casts the column to text. The [seed script](https://github.com/kubarozwadowski/Crescit/blob/main/examples/order_history/seed.sql) gives customer 42 ten orders and grows only the other customers' data. Both versions returned the same ten orders at each scale.

One local run produced these PostgreSQL execution times in milliseconds. Crescit flags a slowdown when the candidate median exceeds the original by at least **both 25% and 10 ms**.

| Orders | Base median | Changed median | Changed range | Changed plan | Latency finding |
| ---: | ---: | ---: | ---: | --- | --- |
| 10,000 | 0.0075 | 0.4485 | 0.441–0.457 | Sequential scan | Below threshold |
| 100,000 | 0.0130 | 4.5535 | 4.344–4.714 | Sequential scan | Below threshold |
| 1,000,000 | 0.0255 | 19.3660 | 18.749–20.226 | Parallel sequential scan | Regression |

The base query used `orders_customer_idx` at every size. At one million orders it recorded a median of 4 shared block accesses (hits plus reads), compared with 5,496 for the changed query. The unchanged controls produced no alerts. Timings and the scale at which the threshold is crossed depend on the data and machine.

## Reproduce the calibration

Run `python scripts/calibrate.py` with Docker running. It starts 20 disposable PostgreSQL containers in sequence, ten for each direction of the order-history comparison. Every run includes an unchanged control. The forward control repeats an indexed lookup and the reverse control repeats a sequential scan.

The pilot looks for no false alerts or missing controls, no incomplete runs, at least nine detections confined to the largest scale, and ten clean faster runs. It writes individual JSON reports and `results/calibration/summary.json` locally. Hardware and load can change the results. The [saved timings](https://github.com/kubarozwadowski/Crescit/blob/main/tests/fixtures/order_history_ms.json) let `python -m pytest tests/test_detector.py` replay the local measurements without starting Docker.

In the recorded PostgreSQL 18.6 pilot, all 10 slowdowns appeared only at one million rows, all 10 reversed comparisons passed, and all 20 controls stayed quiet. At one million rows the median difference across runs was +18.91 ms for the slowdown and −19.91 ms for the faster query. The same data appears in `results/calibration/order_history_ms.json` after a local pilot. This is one synthetic workload on one machine. The noise limits are provisional and need validation on CI runners.
