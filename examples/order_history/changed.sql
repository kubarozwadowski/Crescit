SELECT id, placed_on, total_cents
FROM orders
WHERE customer_id::text = %(customer_id)s::text
ORDER BY placed_on DESC, id DESC;
