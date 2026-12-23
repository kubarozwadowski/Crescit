TRUNCATE orders;

-- Keep the first ten orders fixed. Only other customers' histories grow.
INSERT INTO orders (id, customer_id, placed_on, total_cents)
SELECT n,
       CASE WHEN n <= 10 THEN :'customer_id'::integer
            ELSE :'customer_id'::integer + 1 + (n - 11) / 10 END,
       DATE '2025-01-01' + n % 365,
       100 + (n * 37) % 50000
FROM generate_series(1, :'rows'::integer) AS series(n);

ANALYZE orders;
