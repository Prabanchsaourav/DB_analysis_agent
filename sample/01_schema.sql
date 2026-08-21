-- ---------------------------------------------------------------------------
-- Demo schema for the DB Analysis Agent.
--
-- This schema is DELIBERATELY FLAWED. Every problem the rule engine looks for
-- is planted here exactly once, so a run against this database is also the
-- test of the analyser. The marker comments name the rule that should fire.
-- ---------------------------------------------------------------------------

-- === clean-ish table, but full of PII ======================================
CREATE TABLE customers (
    id            BIGSERIAL PRIMARY KEY,
    full_name     VARCHAR(120)  NOT NULL,
    email         VARCHAR(255)  NOT NULL UNIQUE,     -- PII: contact
    phone         VARCHAR(20),                       -- PII: contact
    date_of_birth DATE,                              -- PII: identity
    address_line1 VARCHAR(200),                      -- PII: contact
    created_at    TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ   NOT NULL DEFAULT now()
);

-- === 1-1 relationship: FK column is also UNIQUE ============================
CREATE TABLE customer_profiles (
    id          BIGSERIAL PRIMARY KEY,
    customer_id BIGINT NOT NULL UNIQUE REFERENCES customers(id),
    preferences JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- === secrets in plain columns + unindexed FK + no timestamps ===============
CREATE TABLE user_accounts (
    id          BIGSERIAL    PRIMARY KEY,
    customer_id BIGINT       NOT NULL REFERENCES customers(id),  -- RULE: fk-no-index
    username    VARCHAR(60)  NOT NULL UNIQUE,
    password    VARCHAR(255) NOT NULL,                           -- RULE: plaintext-secret
    api_token   TEXT,                                            -- RULE: plaintext-secret
    last_login  TIMESTAMPTZ
);                                                               -- RULE: no-timestamps

-- === lookup hierarchy (self-referencing FK) ================================
CREATE TABLE categories (
    id        BIGSERIAL   PRIMARY KEY,
    name      VARCHAR(80) NOT NULL,
    parent_id BIGINT      REFERENCES categories(id)
);
CREATE INDEX idx_categories_parent_id ON categories(parent_id);

-- === naming drift + nullable FK + unbounded TEXT ===========================
CREATE TABLE products (
    id            BIGSERIAL     PRIMARY KEY,
    "SKU"         VARCHAR(40)   NOT NULL UNIQUE,     -- RULE: naming-drift (upper case)
    "productName" VARCHAR(200)  NOT NULL,            -- RULE: naming-drift (camelCase)
    description   TEXT,                              -- RULE: unbounded-text
    price         NUMERIC(12,2) NOT NULL,
    category_id   BIGINT REFERENCES categories(id),  -- RULE: nullable-fk
    created_at    TIMESTAMPTZ   NOT NULL DEFAULT now()
);
CREATE INDEX idx_products_category_id ON products(category_id);

-- === FK type mismatch + implied FK + duplicate index =======================
CREATE TABLE orders (
    id                 BIGSERIAL     PRIMARY KEY,
    customer_id        INTEGER       NOT NULL REFERENCES customers(id),  -- RULE: fk-type-mismatch (int4 -> int8)
    legacy_customer_id BIGINT,                                           -- RULE: implied-fk (no constraint)
    status             VARCHAR(20)   NOT NULL DEFAULT 'pending',
    total_amount       NUMERIC(12,2) NOT NULL,
    created_at         TIMESTAMPTZ   NOT NULL DEFAULT now()
);
CREATE INDEX idx_orders_customer_id  ON orders(customer_id);
CREATE INDEX idx_orders_customer_dup ON orders(customer_id);   -- RULE: duplicate-index

-- === no primary key ========================================================
CREATE TABLE order_items (
    order_id   BIGINT        NOT NULL REFERENCES orders(id),   -- RULE: fk-no-index
    product_id BIGINT        NOT NULL REFERENCES products(id), -- RULE: fk-no-index
    quantity   INTEGER       NOT NULL DEFAULT 1,
    unit_price NUMERIC(12,2) NOT NULL
);                                                             -- RULE: no-primary-key

-- === proper M-N junction table =============================================
CREATE TABLE tags (
    id   BIGSERIAL   PRIMARY KEY,
    name VARCHAR(50) NOT NULL UNIQUE
);
CREATE TABLE product_tags (
    product_id BIGINT NOT NULL REFERENCES products(id),
    tag_id     BIGINT NOT NULL REFERENCES tags(id),
    PRIMARY KEY (product_id, tag_id)                           -- detected as: junction / M-N
);

-- === FK cycle: departments -> employees -> departments ======================
CREATE TABLE departments (
    id         BIGSERIAL    PRIMARY KEY,
    name       VARCHAR(100) NOT NULL,
    manager_id BIGINT                                          -- FK added below to close the cycle
);
CREATE TABLE employees (
    id            BIGSERIAL     PRIMARY KEY,
    full_name     VARCHAR(120)  NOT NULL,
    work_email    VARCHAR(255),                                -- PII: contact
    ssn           VARCHAR(11),                                 -- PII: identity
    salary        NUMERIC(12,2),                               -- PII: financial
    department_id BIGINT REFERENCES departments(id)
);
CREATE INDEX idx_employees_department_id ON employees(department_id);
ALTER TABLE departments
    ADD CONSTRAINT fk_departments_manager
    FOREIGN KEY (manager_id) REFERENCES employees(id);         -- RULE: fk-cycle
CREATE INDEX idx_departments_manager_id ON departments(manager_id);

-- === orphan table: no relationships in or out ==============================
CREATE TABLE app_settings (
    id          BIGSERIAL   PRIMARY KEY,
    key         VARCHAR(80) NOT NULL UNIQUE,
    value       TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);                                                             -- RULE: orphan-table

-- === very wide table (45 columns) ==========================================
CREATE TABLE legacy_customer_import (
    id BIGSERIAL PRIMARY KEY,
    col_01 TEXT, col_02 TEXT, col_03 TEXT, col_04 TEXT, col_05 TEXT,
    col_06 TEXT, col_07 TEXT, col_08 TEXT, col_09 TEXT, col_10 TEXT,
    col_11 TEXT, col_12 TEXT, col_13 TEXT, col_14 TEXT, col_15 TEXT,
    col_16 TEXT, col_17 TEXT, col_18 TEXT, col_19 TEXT, col_20 TEXT,
    col_21 TEXT, col_22 TEXT, col_23 TEXT, col_24 TEXT, col_25 TEXT,
    col_26 TEXT, col_27 TEXT, col_28 TEXT, col_29 TEXT, col_30 TEXT,
    col_31 TEXT, col_32 TEXT, col_33 TEXT, col_34 TEXT, col_35 TEXT,
    col_36 TEXT, col_37 TEXT, col_38 TEXT, col_39 TEXT, col_40 TEXT,
    col_41 TEXT, col_42 TEXT, col_43 TEXT, col_44 TEXT
);                                                             -- RULE: wide-table

-- === a view, to prove views are inventoried separately =====================
CREATE VIEW active_customer_orders AS
    SELECT c.id AS customer_id, c.full_name, o.id AS order_id, o.total_amount
    FROM customers c
    JOIN orders o ON o.customer_id = c.id
    WHERE o.status <> 'cancelled';

-- ===========================================================================
-- Additions that make the demo behave like a real client database.
--
-- The tables above are enough to exercise the rules; these exist so the parts
-- of the report that depend on scale, comments, empty tables and more than one
-- schema have something to show.
-- ===========================================================================

-- === a second schema, with a link back across to public =====================
CREATE SCHEMA hr;

CREATE TABLE hr.payroll_runs (
    id          BIGSERIAL   PRIMARY KEY,
    period      VARCHAR(7)  NOT NULL,
    status      VARCHAR(20) NOT NULL DEFAULT 'draft',
    approved_by BIGINT      REFERENCES employees(id),   -- cross-schema reference
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_payroll_runs_approved_by ON hr.payroll_runs(approved_by);

CREATE TABLE hr.timesheets (
    id            BIGSERIAL     PRIMARY KEY,
    employee_id   BIGINT        NOT NULL REFERENCES employees(id),
    week_starting DATE          NOT NULL,
    hours         NUMERIC(5,2)  NOT NULL,
    created_at    TIMESTAMPTZ   NOT NULL DEFAULT now(),
    UNIQUE (employee_id, week_starting)
);
CREATE INDEX idx_timesheets_employee_id ON hr.timesheets(employee_id);

-- === a feature that was built and never switched on =========================
CREATE TABLE wishlists (
    id          BIGSERIAL   PRIMARY KEY,
    customer_id BIGINT      NOT NULL REFERENCES customers(id),
    product_id  BIGINT      NOT NULL REFERENCES products(id),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_wishlists_customer_id ON wishlists(customer_id);
CREATE INDEX idx_wishlists_product_id  ON wishlists(product_id);
-- deliberately left empty: RULE: zero-row table

-- === comments, the way a conscientious developer would leave them ===========
COMMENT ON TABLE  customers            IS 'Anyone who has placed an order. Created at checkout, never deleted.';
COMMENT ON TABLE  legacy_customer_import IS 'One-off import from the 2019 system. Believed dormant.';
COMMENT ON COLUMN orders.status        IS 'pending -> shipped -> delivered. cancelled is terminal.';
COMMENT ON TABLE  hr.payroll_runs      IS 'One row per monthly payroll cycle.';
