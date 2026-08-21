-- ---------------------------------------------------------------------------
-- Demo rows, so the database behaves like a real one: row estimates are
-- non-zero, the dashboard has something to show, and --exact-counts has
-- something to be exact about.
--
-- The agent never reads any of this data - it only ever asks the catalog how
-- many rows there are. The rows exist so the demo is realistic, not because
-- the analysis needs them.
-- ---------------------------------------------------------------------------

INSERT INTO customers (full_name, email, phone, date_of_birth, address_line1) VALUES
    ('Asha Menon',    'asha.menon@example.com',    '+91-98400-11111', '1991-04-12', '14 Nungambakkam High Rd'),
    ('Rohit Verma',   'rohit.verma@example.com',   '+91-98400-22222', '1988-11-03', '221 Baker Street'),
    ('Lena Fischer',  'lena.fischer@example.com',  '+49-30-555-0134', '1995-07-21', 'Torstrasse 9'),
    ('Sam Okoye',     'sam.okoye@example.com',     '+234-802-555-01', '1983-01-30', '5 Marina Road'),
    ('Priya Nair',    'priya.nair@example.com',    '+91-98400-33333', '1999-09-09', '77 MG Road');

INSERT INTO customer_profiles (customer_id, preferences) VALUES
    (1, '{"newsletter": true,  "theme": "dark"}'),
    (2, '{"newsletter": false, "theme": "light"}'),
    (3, '{"newsletter": true,  "theme": "light"}');

INSERT INTO user_accounts (customer_id, username, password, api_token, last_login) VALUES
    (1, 'asha',  'not-a-real-hash-1', 'demo-token-1', now() - interval '2 days'),
    (2, 'rohit', 'not-a-real-hash-2', 'demo-token-2', now() - interval '9 hours'),
    (3, 'lena',  'not-a-real-hash-3', NULL,           NULL);

INSERT INTO categories (name, parent_id) VALUES
    ('Electronics', NULL),
    ('Audio',       1),
    ('Home',        NULL),
    ('Kitchen',     3);

INSERT INTO products ("SKU", "productName", description, price, category_id) VALUES
    ('SKU-1001', 'Wireless Headphones', 'Over-ear, 30h battery.',   7999.00, 2),
    ('SKU-1002', 'Desk Lamp',           'Adjustable warm/cool.',    1499.00, 3),
    ('SKU-1003', 'Espresso Machine',    'Two-cup, 15 bar pump.',   24999.00, 4),
    ('SKU-1004', 'USB-C Hub',           NULL,                       2999.00, 1),
    ('SKU-1005', 'Kettle',              'Fast boil, 1.7L.',         2199.00, NULL);

INSERT INTO orders (customer_id, legacy_customer_id, status, total_amount) VALUES
    (1, 1,    'shipped',   9498.00),
    (1, 1,    'pending',   2999.00),
    (2, 2,    'delivered', 24999.00),
    (3, NULL, 'cancelled', 1499.00),
    (4, 9999, 'pending',   2199.00);   -- legacy_customer_id 9999 matches no customer

INSERT INTO order_items (order_id, product_id, quantity, unit_price) VALUES
    (1, 1, 1, 7999.00),
    (1, 2, 1, 1499.00),
    (2, 4, 1, 2999.00),
    (3, 3, 1, 24999.00),
    (4, 2, 1, 1499.00),
    (5, 5, 1, 2199.00);

INSERT INTO tags (name) VALUES ('bestseller'), ('clearance'), ('new');

INSERT INTO product_tags (product_id, tag_id) VALUES
    (1, 1), (1, 3), (3, 1), (5, 2);

INSERT INTO departments (name) VALUES
    ('Engineering'), ('Support'), ('Finance');

INSERT INTO employees (full_name, work_email, ssn, salary, department_id) VALUES
    ('Devi Krishnan', 'devi@example.com',   '111-22-3333', 2400000.00, 1),
    ('Tom Alvarez',   'tom@example.com',    '222-33-4444', 1800000.00, 1),
    ('Mei Chen',      'mei@example.com',    '333-44-5555', 1500000.00, 2),
    ('Ola Nordmann',  'ola@example.com',    '444-55-6666', 2100000.00, 3);

UPDATE departments SET manager_id = 1 WHERE id = 1;
UPDATE departments SET manager_id = 3 WHERE id = 2;
UPDATE departments SET manager_id = 4 WHERE id = 3;

INSERT INTO app_settings (key, value) VALUES
    ('maintenance_mode', 'false'),
    ('default_currency', 'INR'),
    ('support_email',    'help@example.com');

INSERT INTO legacy_customer_import (col_01, col_02, col_03) VALUES
    ('legacy-a', 'x', 'y'),
    ('legacy-b', 'x', 'y');

-- ---------------------------------------------------------------------------
-- Bulk rows, so the report has a realistic spread of volume rather than every
-- table holding three records. Generated rather than written out.
--
-- wishlists is deliberately left empty - it is the "feature that was never
-- switched on" the report should ask about.
-- ---------------------------------------------------------------------------

INSERT INTO customers (full_name, email, phone, created_at)
SELECT 'Customer ' || n,
       'customer' || n || '@example.com',
       '+91-98400-' || lpad(n::text, 5, '0'),
       now() - (n || ' hours')::interval
FROM generate_series(1, 1995) AS n;

INSERT INTO orders (customer_id, status, total_amount, created_at)
SELECT (random() * 1900 + 5)::int,
       (ARRAY['pending', 'shipped', 'delivered', 'cancelled'])[1 + floor(random() * 4)],
       round((random() * 25000 + 500)::numeric, 2),
       now() - (n || ' minutes')::interval
FROM generate_series(1, 4995) AS n;

INSERT INTO order_items (order_id, product_id, quantity, unit_price)
SELECT o.id,
       1 + floor(random() * 5)::int,
       1 + floor(random() * 3)::int,
       round((random() * 9000 + 500)::numeric, 2)
FROM orders o, generate_series(1, 3) AS n
WHERE o.id > 5 AND random() < 0.8;

INSERT INTO hr.payroll_runs (period, status, approved_by)
SELECT to_char(now() - (n || ' months')::interval, 'YYYY-MM'),
       CASE WHEN n = 1 THEN 'draft' ELSE 'approved' END,
       1 + floor(random() * 4)::int
FROM generate_series(1, 18) AS n;

INSERT INTO hr.timesheets (employee_id, week_starting, hours)
SELECT e.id,
       (date_trunc('week', now()) - (w || ' weeks')::interval)::date,
       round((30 + random() * 15)::numeric, 2)
FROM employees e, generate_series(1, 40) AS w;
