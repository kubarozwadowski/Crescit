# Crescit implementation roadmap

Crescit compares two versions of a PostgreSQL query as the dataset grows. The first release should show a developer where a slowdown becomes significant, what changed in the execution plan and how to reproduce the result locally.

**Current status** — M0 passed twice on fresh databases. [Run the experiment and see measured results](README.md#run-the-first-experiment). The next milestone is a reusable runner for user-supplied fixtures.

## Schedule

Target a working prototype in three weeks at about 20 focused hours per week. The 34–53 hour estimate assumes assisted development, one PostgreSQL version and narrow demos of the optional integrations. Reassess after the first CI run. Prioritize reliable measurements and the PR review if integration work takes longer.

| Target | Milestone | Acceptance test |
| --- | --- | --- |
| Week 1 · complete | M0. Reproduce the slowdown | Both queries return the same ten orders. Only the larger dataset crosses the latency threshold and all unchanged controls stay quiet. |
| Week 1 · next | M1. Reusable runner | A second fixture runs without editing Python. Bind parameters, validate actual dataset sizes, enforce timeouts and remove the disposable database even on failure. |
| Week 1 | M2. Local CLI | `crescit compare` prints a table and writes versioned JSON with samples, plan evidence, findings and coverage. |
| Week 1 | M3. Calibrate the rules | Test unchanged, faster, slower, noisy, near-zero and timeout cases. Save measurements for deterministic detector tests. |
| Week 1 | M4. GitHub MVP | A real PR publishes an artifact and an advisory comment. Fixing the query updates that same comment. |
| Week 2 | M5. Diagnostics | Link plan evidence to causes on a fixed evaluation suite and record exhaustive results. |
| Week 2 | M6. Adaptive benchmarking | Compare time, executions, coverage and missed regressions against exhaustive measurements. |
| Week 2 | M7. Validate a fix | Check one optimization for equivalent results and measure its effect at the affected scales. |
| Week 3 | M8. MCP and evaluation | Investigate one case under a budget, compare all four approaches, document limitations and publish reproduction instructions. |
| Optional | M9. Chrome extension | Display the report for the current commit and handle missing, expired and stale results. |

## M1 checklist

- [ ] Extract the database lifecycle and paired trial logic from [the experiment](examples/order_history/run.py). Keep order-specific assumptions in the example.
- [ ] Load a fixture manifest from `crescit.toml` with schema, seed script, query parameters, scale list, repetitions and timeouts. Use Psycopg for binding values.
- [ ] Verify a second fixture can run with different sizes and parameters. Exercise invalid SQL, timeout and cleanup paths.
- [ ] Re-run the original fixture and verify its quiet controls and large-scale finding survive the change.

## First release design

Keep the CLI, GitHub Action and eventual MCP server on one Python engine. Use Psycopg for parameters and database access, Docker for disposable databases and pytest for unit and integration tests.

| Component | Responsibility |
| --- | --- |
| Configuration | Map each tracked SQL file to one named parameter set, schema, seed script and scale list. Validate repetition counts, timeouts and thresholds. |
| Runner | Create each dataset once, refresh statistics, run paired trials with a restricted read-only role, enforce statement and total time limits, and clean up. |
| Measurements | Capture PostgreSQL execution time, shared hits and reads, temporary writes and original JSON plans. Record PostgreSQL version, settings, seed, actual sizes and sample order. |
| Detector | Apply rules to saved measurements without a live database. Compare plan structure and attach evidence. Keep each rule independently testable. |
| Reporting | Produce a versioned JSON report. Render the terminal table and PR summary from that report. Include commit IDs in CI and omit sensitive parameter values from public summaries. |

### Proposed CLI for milestone 2

```sh
crescit compare examples/order_history/base.sql examples/order_history/changed.sql \
  --config examples/order_history/crescit.toml --json report.json
```

### Measurement and verdict rules

- Start with warm-cache runs. Use `EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON)`. Label the time as PostgreSQL execution time. Use root plan counters for query totals because parent counters include child activity. Keep per-node counts for diagnostics. See [PostgreSQL EXPLAIN](https://www.postgresql.org/docs/current/sql-explain.html) and [Using EXPLAIN](https://www.postgresql.org/docs/current/using-explain.html).
- Start with the brief's configurable latency threshold of **both 25% and 10 ms slower** at any scale. Treat a repeatable candidate timeout with a completing base as a regression. Keep the shared-read rule of **both 50% and 100 additional blocks** and the **100 additional temporary blocks written** rule as warnings during calibration.
- Report shared hits and reads separately. A warmed-up query may do substantial work with few reads. Track hits plus reads as a diagnostic for work performed. Avoid inferring physical disk traffic from these counts.
- Compare adjacent scales and smallest to largest. Start with a growth warning when the candidate growth factor is at least 1.5 times the base growth factor. Suppress ratios with near-zero or unstable inputs and explain why. Calibrate minimum useful values on control runs. Never flag a plan change alone.
- Keep **finding** and **coverage** separate. A confirmed regression at medium scale remains visible if the large run fails. A failed baseline, noisy comparison, missing dataset or exhausted budget cannot produce an overall clean result. Show new queries without a baseline as unpaired.
- Keep PR feedback advisory until repeated CI controls show acceptable noise. As a first calibration target, run ten independent unchanged comparisons and ten known regressions locally. Aim for zero false alerts and at least nine detections. Publish counts and repeat on CI before deciding whether to block merges. These are pilot targets, not statistical guarantees.

### GitHub scope

- Compare the PR merge base against its head for explicitly configured, modified files containing one parameterized `SELECT` each. Use the same trusted schema, seed, settings and parameters on both sides. Flag incompatible schema changes as unsupported. Defer migrations, multi-statement files and rename inference.
- Keep benchmark execution separate from comment publishing. Give the benchmark job no secrets or write access, use disposable infrastructure, and load the runner and seed logic from a trusted revision. Treat PR SQL and uploaded results as untrusted. Validate report size, structure and commit identity before publishing. Never execute PR code in a privileged job. See [GitHub Actions secure use](https://docs.github.com/en/actions/reference/security/secure-use).
- Start with same-repository PR comments. Where write access is unavailable, provide a workflow summary and artifact. Include the first affected scale, base and candidate medians, absolute and relative changes, plan evidence, coverage and a link to the detailed report. Avoid publishing raw plans containing private values.

## What to build after the MVP

1. **Create a fixed evaluation suite.** Include unchanged controls, a faster rewrite, lost index access, skewed estimates, repeated inner scans and a spilling join. Include at least one regression visible only at the largest scale. Freeze the comparison grid and reserve cases for evaluation before tuning adaptive rules.
2. **Test whether adaptive work pays off.** With two queries and three scales, there may be little room to save time. Start by stopping after a confirmed regression when only a verdict is needed. Retain the largest scale for apparently healthy queries. Measure savings including setup, record untested cases and report coverage alongside precision and recall.
3. **Validate one fix end to end.** For a rewrite, check results on the fixtures before reporting a speedup. For an index, measure build cost and size as well as query improvement. Limit conclusions to the tested data.
4. **Compare static plans, exhaustive runs, deterministic adaptation and agent-driven adaptation.** Use repeatable exhaustive measurements as the reference for the tested scenarios. Give both adaptive methods comparable budgets. Track wall time, executions, CPU, buffer activity, temporary I/O, verified improvements and token cost. Enforce the limits inside the engine.
5. **Build the extension only if the PR comment is too limited.** Prototype artifact access and authentication before designing the panel. Reuse the JSON report and keep all analysis in the engine.

Defer ORM extraction, automatic data generation, historical storage, cross-run benchmark caching, multi-database support and broad configuration searches. Revisit them when a concrete example needs them.
