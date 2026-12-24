INSERT INTO teams VALUES (1, %(team)s), (2, 'Other');
INSERT INTO tickets
SELECT n, 1 + mod(n, 2), 1 + mod(n, 3)
FROM generate_series(1, %(rows)s::integer) AS t(n);
