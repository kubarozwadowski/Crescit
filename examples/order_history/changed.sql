SELECT id, placed_on, total_cents
FROM orders
WHERE customer_id::text = :'customer_id'
ORDER BY placed_on DESC, id DESC;
