SELECT id, placed_on, total_cents
FROM orders
WHERE customer_id = CAST(%(customer_id)s AS integer)
ORDER BY placed_on DESC, id DESC;
