CREATE ROLE benchmark_reader;

CREATE TABLE orders (
    id integer PRIMARY KEY,
    customer_id integer NOT NULL,
    placed_on date NOT NULL,
    total_cents integer NOT NULL
);
CREATE INDEX orders_customer_idx ON orders (customer_id);
GRANT SELECT ON orders TO benchmark_reader;
