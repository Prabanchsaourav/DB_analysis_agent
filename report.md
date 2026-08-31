# Database Analysis Report

- **Source**: ddl (postgres)
- **Schemas**: , hr
- **Extracted**: 2026-08-24T15:27:15.458770
- **Report generated**: 2026-08-24T15:29:18
- **Tables**: 16 · **Views**: 0

> This analysis reads database metadata only. No table rows were read; row counts come from the database's own catalog estimates unless marked *exact*.

## Summary

- Tables: **16**
- Declared relationships: **14**
- Relationships implied by naming but not enforced: **1**
- Junction (many-to-many) tables: **1**
- Tables with no relationships: **2**
- Foreign key cycles: **0**

## Relationships

| From | Columns | To | Cardinality | Enforced |
| --- | --- | --- | --- | --- |
| customer_profiles | customer_id | customers | 1-1 | yes |
| user_accounts | customer_id | customers | 1-N | yes |
| categories | parent_id | categories | 1-N | yes |
| products | category_id | categories | 1-N | yes |
| orders | customer_id | customers | 1-N | yes |
| order_items | order_id | orders | 1-N | yes |
| order_items | product_id | products | 1-N | yes |
| product_tags | product_id | products | M-N | yes |
| product_tags | tag_id | tags | M-N | yes |
| employees | department_id | departments | 1-N | yes |
| payroll_runs | approved_by | employees | 1-N | yes |
| timesheets | employee_id | employees | 1-N | yes |
| wishlists | customer_id | customers | 1-N | yes |
| wishlists | product_id | products | 1-N | yes |
| orders | legacy_customer_id | customers | 1-N | **no** (medium confidence) |

**Junction tables (many-to-many):** product_tags

**Self-referencing tables:** categories

**Tables with no relationships:** app_settings, legacy_customer_import

**Most connected tables:**

- `customers` — referenced by 4, references 0
- `products` — referenced by 3, references 1
- `categories` — referenced by 2, references 1
- `employees` — referenced by 2, references 1
- `order_items` — referenced by 0, references 2

## Entity relationship diagram

```mermaid
erDiagram
    app_settings {
        bigserial id PK
        varchar_80 key
        text value
        timestamptz updated_at
    }
    categories {
        bigserial id PK
        varchar_80 name
        bigint parent_id FK
    }
    customer_profiles {
        bigserial id PK
        bigint customer_id FK
        jsonb preferences
        timestamptz created_at
    }
    customers {
        bigserial id PK
        varchar_120 full_name
        varchar_255 email
        varchar_20 phone
        date date_of_birth
        varchar_200 address_line1
        timestamptz created_at
        timestamptz updated_at
    }
    departments {
        bigserial id PK
        varchar_100 name
        bigint manager_id
    }
    employees {
        bigserial id PK
        varchar_120 full_name
        varchar_255 work_email
        varchar_11 ssn
        decimal_12_2 salary
        bigint department_id FK
    }
    legacy_customer_import {
        bigserial id PK
        text col_01
        text col_02
        text col_03
        text col_04
        text col_05
        text col_06
        text col_07
        text col_08
        text col_09
        text col_10
        text col_11
        string plus_33_more_columns
    }
    order_items {
        bigint order_id FK
        bigint product_id FK
        int quantity
        decimal_12_2 unit_price
    }
    orders {
        bigserial id PK
        int customer_id FK
        bigint legacy_customer_id
        varchar_20 status
        decimal_12_2 total_amount
        timestamptz created_at
    }
    payroll_runs {
        bigserial id PK
        varchar_7 period
        varchar_20 status
        bigint approved_by FK
        timestamptz created_at
    }
    product_tags {
        bigint product_id PK
        bigint tag_id PK
    }
    products {
        bigserial id PK
        varchar_40 SKU
        varchar_200 productName
        text description
        decimal_12_2 price
        bigint category_id FK
        timestamptz created_at
    }
    tags {
        bigserial id PK
        varchar_50 name
    }
    timesheets {
        bigserial id PK
        bigint employee_id FK
        date week_starting
        decimal_5_2 hours
        timestamptz created_at
    }
    user_accounts {
        bigserial id PK
        bigint customer_id FK
        varchar_60 username
        varchar_255 password
        text api_token
        timestamptz last_login
    }
    wishlists {
        bigserial id PK
        bigint customer_id FK
        bigint product_id FK
        timestamptz created_at
    }
    customers ||--|| customer_profiles : "customer_id"
    customers ||--o{ user_accounts : "customer_id"
    categories ||--o{ categories : "parent_id"
    categories ||--o{ products : "category_id"
    customers ||--o{ orders : "customer_id"
    orders ||--o{ order_items : "order_id"
    products ||--o{ order_items : "product_id"
    products ||--o{ product_tags : "product_id"
    tags ||--o{ product_tags : "tag_id"
    departments ||--o{ employees : "department_id"
    employees ||--o{ payroll_runs : "approved_by"
    employees ||--o{ timesheets : "employee_id"
    customers ||--o{ wishlists : "customer_id"
    products ||--o{ wishlists : "product_id"
    customers ||..o{ orders : "legacy_customer_id (implied)"
```

## Tables

### `app_settings`

Rows: unknown · Columns: 4 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| key | VARCHAR(80) | no |  |  |
| value | TEXT | yes |  |  |
| updated_at | TIMESTAMPTZ | no | CURRENT_TIMESTAMP |  |

### `categories`

Rows: unknown · Columns: 3 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| name | VARCHAR(80) | no |  |  |
| parent_id | BIGINT | yes |  | FK |

- FK: (parent_id) -> categories(id)

- index `idx_categories_parent_id` on (parent_id)

### `customer_profiles`

Rows: unknown · Columns: 4 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| customer_id | BIGINT | no |  | FK |
| preferences | JSONB | yes |  |  |
| created_at | TIMESTAMPTZ | no | CURRENT_TIMESTAMP |  |

- FK: (customer_id) -> customers(id)

### `customers`

Rows: unknown · Columns: 8 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| full_name | VARCHAR(120) | no |  |  |
| email | VARCHAR(255) | no |  |  |
| phone | VARCHAR(20) | yes |  |  |
| date_of_birth | DATE | yes |  |  |
| address_line1 | VARCHAR(200) | yes |  |  |
| created_at | TIMESTAMPTZ | no | CURRENT_TIMESTAMP |  |
| updated_at | TIMESTAMPTZ | no | CURRENT_TIMESTAMP |  |

### `departments`

Rows: unknown · Columns: 3 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| name | VARCHAR(100) | no |  |  |
| manager_id | BIGINT | yes |  |  |

- index `idx_departments_manager_id` on (manager_id)

### `employees`

Rows: unknown · Columns: 6 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| full_name | VARCHAR(120) | no |  |  |
| work_email | VARCHAR(255) | yes |  |  |
| ssn | VARCHAR(11) | yes |  |  |
| salary | DECIMAL(12, 2) | yes |  |  |
| department_id | BIGINT | yes |  | FK |

- FK: (department_id) -> departments(id)

- index `idx_employees_department_id` on (department_id)

### `legacy_customer_import`

Rows: unknown · Columns: 45 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| col_01 | TEXT | yes |  |  |
| col_02 | TEXT | yes |  |  |
| col_03 | TEXT | yes |  |  |
| col_04 | TEXT | yes |  |  |
| col_05 | TEXT | yes |  |  |
| col_06 | TEXT | yes |  |  |
| col_07 | TEXT | yes |  |  |
| col_08 | TEXT | yes |  |  |
| col_09 | TEXT | yes |  |  |
| col_10 | TEXT | yes |  |  |
| col_11 | TEXT | yes |  |  |
| col_12 | TEXT | yes |  |  |
| col_13 | TEXT | yes |  |  |
| col_14 | TEXT | yes |  |  |
| col_15 | TEXT | yes |  |  |
| col_16 | TEXT | yes |  |  |
| col_17 | TEXT | yes |  |  |
| col_18 | TEXT | yes |  |  |
| col_19 | TEXT | yes |  |  |
| col_20 | TEXT | yes |  |  |
| col_21 | TEXT | yes |  |  |
| col_22 | TEXT | yes |  |  |
| col_23 | TEXT | yes |  |  |
| col_24 | TEXT | yes |  |  |
| col_25 | TEXT | yes |  |  |
| col_26 | TEXT | yes |  |  |
| col_27 | TEXT | yes |  |  |
| col_28 | TEXT | yes |  |  |
| col_29 | TEXT | yes |  |  |
| col_30 | TEXT | yes |  |  |
| col_31 | TEXT | yes |  |  |
| col_32 | TEXT | yes |  |  |
| col_33 | TEXT | yes |  |  |
| col_34 | TEXT | yes |  |  |
| col_35 | TEXT | yes |  |  |
| col_36 | TEXT | yes |  |  |
| col_37 | TEXT | yes |  |  |
| col_38 | TEXT | yes |  |  |
| col_39 | TEXT | yes |  |  |
| col_40 | TEXT | yes |  |  |
| col_41 | TEXT | yes |  |  |
| col_42 | TEXT | yes |  |  |
| col_43 | TEXT | yes |  |  |
| col_44 | TEXT | yes |  |  |

### `order_items`

Rows: unknown · Columns: 4 · Primary key: **none**

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| order_id | BIGINT | no |  | FK |
| product_id | BIGINT | no |  | FK |
| quantity | INT | no | 1 |  |
| unit_price | DECIMAL(12, 2) | no |  |  |

- FK: (order_id) -> orders(id)
- FK: (product_id) -> products(id)

### `orders`

Rows: unknown · Columns: 6 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| customer_id | INT | no |  | FK |
| legacy_customer_id | BIGINT | yes |  |  |
| status | VARCHAR(20) | no | 'pending' |  |
| total_amount | DECIMAL(12, 2) | no |  |  |
| created_at | TIMESTAMPTZ | no | CURRENT_TIMESTAMP |  |

- FK: (customer_id) -> customers(id)

- index `idx_orders_customer_id` on (customer_id)
- index `idx_orders_customer_dup` on (customer_id)

### `payroll_runs`

Rows: unknown · Columns: 5 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| period | VARCHAR(7) | no |  |  |
| status | VARCHAR(20) | no | 'draft' |  |
| approved_by | BIGINT | yes |  | FK |
| created_at | TIMESTAMPTZ | no | CURRENT_TIMESTAMP |  |

- FK: (approved_by) -> employees(id)

- index `idx_payroll_runs_approved_by` on (approved_by)

### `product_tags`

Rows: unknown · Columns: 2 · Primary key: product_id, tag_id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| product_id | BIGINT | no |  | PK, FK |
| tag_id | BIGINT | no |  | PK, FK |

- FK: (product_id) -> products(id)
- FK: (tag_id) -> tags(id)

### `products`

Rows: unknown · Columns: 7 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| SKU | VARCHAR(40) | no |  |  |
| productName | VARCHAR(200) | no |  |  |
| description | TEXT | yes |  |  |
| price | DECIMAL(12, 2) | no |  |  |
| category_id | BIGINT | yes |  | FK |
| created_at | TIMESTAMPTZ | no | CURRENT_TIMESTAMP |  |

- FK: (category_id) -> categories(id)

- index `idx_products_category_id` on (category_id)

### `tags`

Rows: unknown · Columns: 2 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| name | VARCHAR(50) | no |  |  |

### `timesheets`

Rows: unknown · Columns: 5 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| employee_id | BIGINT | no |  | FK |
| week_starting | DATE | no |  |  |
| hours | DECIMAL(5, 2) | no |  |  |
| created_at | TIMESTAMPTZ | no | CURRENT_TIMESTAMP |  |

- FK: (employee_id) -> employees(id)

- index `idx_timesheets_employee_id` on (employee_id)

### `user_accounts`

Rows: unknown · Columns: 6 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| customer_id | BIGINT | no |  | FK |
| username | VARCHAR(60) | no |  |  |
| password | VARCHAR(255) | no |  |  |
| api_token | TEXT | yes |  |  |
| last_login | TIMESTAMPTZ | yes |  |  |

- FK: (customer_id) -> customers(id)

### `wishlists`

Rows: unknown · Columns: 4 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | BIGSERIAL | no |  | PK |
| customer_id | BIGINT | no |  | FK |
| product_id | BIGINT | no |  | FK |
| created_at | TIMESTAMPTZ | no | CURRENT_TIMESTAMP |  |

- FK: (customer_id) -> customers(id)
- FK: (product_id) -> products(id)

- index `idx_wishlists_customer_id` on (customer_id)
- index `idx_wishlists_product_id` on (product_id)
