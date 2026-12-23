SELECT id, placed_on, total_cents
FROM orders
WHERE customer_id = :'customer_id'::integer
ORDER BY placed_on DESC, id DESC;
