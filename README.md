# Crescit

Test today's SQL against tomorrow's data.

Crescit is a PostgreSQL performance regression testing project. The first working example compares two versions of an order history query at three dataset sizes. The general-purpose CLI and GitHub Action are [on the roadmap](ROADMAP.md).

## Run the first experiment

With Python 3.9+ and Docker running, execute this command from the project root.

```sh
python3 examples/order_history/run.py
```

The script runs the bundled SQL in a fresh, isolated PostgreSQL 18.6 container and removes it afterwards. The first run may download the pinned image. No local database credentials or Python packages are needed.

Each completed run overwrites `results/order_history.json` with seed times, execution order, raw JSON plans, buffer counts, medians and verdicts. The script exits successfully if the smallest comparison stays below the latency threshold, the largest crosses it and all unchanged controls stay quiet. A query error, unexpected result or failed expectation exits nonzero.

## What changes at scale?

The [original query](examples/order_history/base.sql) compares the indexed integer customer ID with an integer. The [changed query](examples/order_history/changed.sql) casts the column to text. The [seed script](examples/order_history/seed.sql) gives customer 42 ten orders and grows only the other customers' data. Both versions must return identical rows in the same order before measurement.

The first two runs on fresh databases both flagged only the million-row comparison. These measurements come from the second run. Times are PostgreSQL execution times in milliseconds.

| Orders | Base median | Changed median | Changed range | Changed plan | Latency finding |
| ---: | ---: | ---: | ---: | --- | --- |
| 10,000 | 0.0090 | 0.6775 | 0.641–0.761 | Sequential scan | Below threshold |
| 100,000 | 0.0175 | 5.7295 | 4.464–6.311 | Sequential scan | Below threshold |
| 1,000,000 | 0.0195 | 19.1115 | 18.458–21.314 | Parallel sequential scan | Regression |

The base query used `orders_customer_idx` at every size. At one million orders it recorded a median of 4 shared block accesses (hits plus reads), compared with 5,496 for the changed query. The full run took 7.3 seconds with the image already present.

Each comparison warms up both versions once, then alternates which runs first across six pairs. The latency rule requires a median increase of **both 25% and 10 ms**. The sub-millisecond difference on the smallest dataset illustrates why the absolute threshold matters. Repeating the procedure with the original query on both sides produced no alerts.

These observations apply to the bundled fixture and test environment. Hardware and database settings can change the timings and the scale at which the threshold is crossed.
