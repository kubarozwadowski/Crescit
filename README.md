# Crescit

Test today's SQL against tomorrow's data.

Crescit compares two PostgreSQL queries as a dataset grows. The Python engine accepts a TOML manifest and SQL files. The CLI and GitHub Action are planned.

## Run the first experiment

Start local Docker and run these commands from the project root with Python 3.9 or newer.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python examples/order_history/run.py
```

The first run may download the pinned PostgreSQL 18.6 image. Crescit starts a disposable container on a random loopback port with temporary credentials, creates a fresh database for each scale and removes the container afterwards. No existing database connection is needed.

The script writes `results/order_history.json` and exits successfully when the smallest comparison stays below the latency threshold, the largest crosses it and every unchanged control stays quiet. These expectations belong to this example.

## Benchmark a different workload

The [tickets example](examples/tickets/crescit.toml) compares two ways to count tickets across a pair of related tables. It uses a string and an integer parameter, two scales and three repetitions per side.

```python
from crescit import benchmark

report = benchmark("examples/tickets/crescit.toml")
if not report["complete"]:
    raise RuntimeError(report["error"])

for scale in report["scales"]:
    trial = scale["changed"]
    print(scale["rows"], trial["median_ms"], trial["regression"])
```

Pass `control=True` to also benchmark the base query against itself on each dataset. The report includes raw plans in execution order, PostgreSQL settings, seed durations, median block counts and latency findings. A complete report can contain regressions. A timeout, SQL error or row mismatch stops the run with `complete=False`, an error identifying the stage and any previously completed measurements. Invalid manifest options and missing files raise before Docker starts.

### Write a fixture

Copy [examples/tickets](examples/tickets) and edit the SQL files and manifest. Paths resolve relative to `crescit.toml`. Use trusted local files and synthetic parameters. The schema and seed run with database administrator privileges, and reports can contain parameter values and query details.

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
- Use Psycopg placeholders such as `%(team)s` without SQL quotes. The seed also receives `%(rows)s`. Use `%%` for a literal percent in a parameterized script. See the [seed](examples/tickets/seed.sql) and [base query](examples/tickets/base.sql).
- Supply one read-only `SELECT` per query file. Both run as a dedicated reader against the same dataset. For small, deterministically ordered results, set `expected_rows` to check the count and compare returned values before timing. Omit it to skip fetching results.
- Choose strictly increasing positive row counts. Each side gets one warm-up followed by `repetitions` timed executions (default 6), alternating which side goes first.
- `statement_timeout_ms` limits individual query executions (default 10,000). `total_timeout_s` budgets startup, setup and trials (default 120). Allow extra time for container cleanup.

## What changes at scale?

The [original order query](examples/order_history/base.sql) compares an indexed integer customer ID with an integer. The [changed query](examples/order_history/changed.sql) casts the column to text. The [seed script](examples/order_history/seed.sql) gives customer 42 ten orders and grows only the other customers' data. Both versions returned the same ten orders at each scale.

One local run produced these PostgreSQL execution times in milliseconds. Crescit flags a slowdown when the candidate median exceeds the original by at least **both 25% and 10 ms**.

| Orders | Base median | Changed median | Changed range | Changed plan | Latency finding |
| ---: | ---: | ---: | ---: | --- | --- |
| 10,000 | 0.0075 | 0.4485 | 0.441–0.457 | Sequential scan | Below threshold |
| 100,000 | 0.0130 | 4.5535 | 4.344–4.714 | Sequential scan | Below threshold |
| 1,000,000 | 0.0255 | 19.3660 | 18.749–20.226 | Parallel sequential scan | Regression |

The base query used `orders_customer_idx` at every size. At one million orders it recorded a median of 4 shared block accesses (hits plus reads), compared with 5,496 for the changed query. The unchanged controls produced no alerts. Timings and the scale at which the threshold is crossed depend on the data and machine.

## Development

```sh
python -m pip install -e '.[dev]'
python -m pytest -m 'not docker'  # unit tests only
python -m pytest                 # includes Docker integration tests
ruff check .
```
