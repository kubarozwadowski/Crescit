-- Keep the first ten orders fixed. Only other customers' histories grow.
INSERT INTO orders (id, customer_id, placed_on, total_cents)
SELECT n,
       CASE WHEN n <= 10 THEN %(customer_id)s::integer
            ELSE %(customer_id)s::integer + 1 + (n - 11) / 10 END,
       DATE '2025-01-01' + mod(n, 365),
       100 + mod(n * 37, 50000)
FROM generate_series(1, %(rows)s::integer) AS series(n);
