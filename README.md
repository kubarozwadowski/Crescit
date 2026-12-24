# Crescit

Crescit compares two PostgreSQL queries to find slowdowns that only show up as your data grows. It runs both versions on the same data at each size and shows how execution time, buffer usage, and query plans change.

## Install

You'll need Python 3.9+ and Docker running locally. Crescit creates a temporary PostgreSQL database for each size and cleans up afterwards. You don't need production credentials.

```sh
pipx install crescit
```

You can also use `python -m pip install crescit` in a virtual environment.

## Example — checking an order count

Your application counts orders for one customer. Casting `customer_id` to text gives the same count here, but PostgreSQL may scan the whole table instead of using the index.

```sql
-- before.sql
SELECT count(*) FROM orders WHERE customer_id = %(customer_id)s;
```

```sql
-- after.sql
SELECT count(*) FROM orders WHERE customer_id::text = %(customer_id)s::text;
```

Save each query in its own file. Create `crescit.toml` alongside them. Paths in this file are relative to its directory.

```toml
schema = "schema.sql"
seed = "seed.sql"
table = "orders"
base = "before.sql"
candidate = "after.sql"
scales = [10_000, 100_000, 1_000_000]

[params]
customer_id = 42
```

Use your own trusted schema and seed scripts or save the two files below. The seed must insert exactly `%(rows)s` rows into the configured table. Here, each customer gets ten orders.

```sql
-- schema.sql
CREATE TABLE orders (id integer PRIMARY KEY, customer_id integer NOT NULL);
CREATE INDEX orders_customer_idx ON orders (customer_id);
```

```sql
-- seed.sql
INSERT INTO orders (id, customer_id)
SELECT n, (n - 1) / 10 + 1
FROM generate_series(1, %(rows)s::integer) AS series(n);
```

Run the comparison from that directory.

```sh
crescit compare
```

In one local run, the slowdown crossed the default threshold of **both 25% and 10 ms** only at one million orders. Your timings will vary.

| Orders | Before (median) | After (median) | Result |
| ---: | ---: | ---: | --- |
| 10,000 | 0.0105 ms | 0.4505 ms | OK |
| 100,000 | 0.0160 ms | 4.4980 ms | OK |
| 1,000,000 | 0.0135 ms | 18.1825 ms | **Regression** |

At that size, Crescit showed the plan changing from an index-only scan to a parallel sequential scan.

## Commands

| Command | What it does |
| --- | --- |
| `crescit compare` | Run the query pair in `./crescit.toml`. |
| `crescit compare before.sql after.sql` | Override the two query files and keep the configured database setup. |
| `crescit compare -c db/crescit.toml` | Use a configuration file in another directory. |
| `crescit compare --control` | Also compare the original query with itself to check for timing noise. |
| `crescit compare --json report.json` | Save measurements and execution plans. Use `--json -` for JSON on stdout. |
| `crescit compare --help` | List all comparison options. |

**Exit codes** — `0` passed, possibly with warnings · `1` regression · `2` invalid input or output · `3` incomplete or inconclusive.

[Configuration, GitHub reviews, Python API, and reports](https://github.com/kubarozwadowski/Crescit/blob/main/docs/reference.md) · [PyPI](https://pypi.org/project/crescit/) · [MIT License](https://github.com/kubarozwadowski/Crescit/blob/main/LICENSE)
