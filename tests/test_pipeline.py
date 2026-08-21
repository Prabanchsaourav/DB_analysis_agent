"""End-to-end tests for the analysis pipeline.

The demo database in sample/ is Postgres and needs Docker. These tests build an
equivalent SQLite database in a temp directory instead, so the whole pipeline -
introspection, relation mapping, rules, report - is exercised by `pytest` alone
with nothing running.

Everything the rule engine should catch is planted in TEST_SCHEMA below, so a
rule that silently stops firing fails a test.
"""

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

# Each module resolves its output paths at import time, so the environment has
# to be set before the imports below.
_TMP = Path(tempfile.mkdtemp(prefix="db-analysis-test-"))
_DB_PATH = _TMP / "test.db"
os.environ["OUTPUT_DIR"] = str(_TMP / "output")
os.environ["DB_URL"] = f"sqlite:///{_DB_PATH.as_posix()}"
os.environ["INPUT_MODE"] = "live"
# Every module calls load_dotenv() on import, so anything left unset here is
# filled in from the developer's .env - and DB_SCHEMAS=public would make this
# SQLite fixture look like an empty database. Pin the whole contract.
os.environ["DB_SCHEMAS"] = ""
os.environ["ENABLE_ANALYSIS"] = "true"
os.environ["ENABLE_LLM"] = "false"
os.environ["EXACT_ROW_COUNTS"] = "false"

from db_connector import WriteAttemptError, assert_select_only  # noqa: E402
from pii_classifier import classify_column  # noqa: E402
from relation_mapper import map_relations  # noqa: E402
from report_builder import build_report  # noqa: E402
from schema_analyzer import analyze, rule_fk_type_mismatch  # noqa: E402
from schema_extractor import extract  # noqa: E402

TEST_SCHEMA = """
CREATE TABLE customers (
    id    INTEGER PRIMARY KEY,
    email TEXT NOT NULL,
    phone TEXT,
    created_at TEXT
);
CREATE TABLE user_accounts (
    id          INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),   -- fk-no-index
    password    TEXT NOT NULL                                -- plaintext-secret
);
CREATE TABLE products (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE orders (
    id                 INTEGER PRIMARY KEY,
    customer_id        INTEGER NOT NULL REFERENCES customers(id),
    legacy_customer_id INTEGER,                               -- implied-fk
    total              REAL NOT NULL
);
CREATE INDEX idx_orders_customer     ON orders(customer_id);
CREATE INDEX idx_orders_customer_dup ON orders(customer_id);  -- duplicate-index
CREATE TABLE order_items (
    order_id   INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    qty        INTEGER NOT NULL
);                                                            -- no-primary-key
CREATE TABLE tags (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE product_tags (
    product_id INTEGER NOT NULL REFERENCES products(id),
    tag_id     INTEGER NOT NULL REFERENCES tags(id),
    PRIMARY KEY (product_id, tag_id)
);                                                            -- junction / M-N
CREATE TABLE departments (
    id         INTEGER PRIMARY KEY,
    manager_id INTEGER REFERENCES employees(id)
);
CREATE TABLE employees (
    id            INTEGER PRIMARY KEY,
    ssn           TEXT,
    salary        REAL,
    department_id INTEGER REFERENCES departments(id)
);                                                            -- fk-cycle with departments
CREATE TABLE app_settings (
    id    INTEGER PRIMARY KEY,
    key   TEXT,
    value TEXT
);                                                            -- orphan-table
"""


@pytest.fixture(scope="module")
def pipeline():
    connection = sqlite3.connect(_DB_PATH)
    connection.executescript(TEST_SCHEMA)
    connection.commit()
    connection.close()

    schema = extract("live")
    relations = map_relations(schema)
    findings = analyze(schema, relations)
    report = build_report(schema, relations, findings, redact=True)
    return {"schema": schema, "relations": relations, "findings": findings, "report": report}


def rules_for(findings, rule):
    return [f for f in findings["findings"] if f["rule"] == rule]


# --- the read-only guard ---------------------------------------------------

@pytest.mark.parametrize("sql", [
    "SELECT created_at FROM users",
    "WITH t AS (SELECT 1) SELECT * FROM t",
    "select * from settings where updated_at > now()",
])
def test_guard_allows_reads(sql):
    assert assert_select_only(sql) == sql


@pytest.mark.parametrize("sql", [
    "INSERT INTO users (id) VALUES (1)",
    "UPDATE users SET name = 'x'",
    "DELETE FROM users",
    "DROP TABLE users",
    "TRUNCATE users",
    "SELECT 1; DROP TABLE users",
    "CREATE TABLE t (x int)",
    "GRANT ALL ON users TO public",
])
def test_guard_blocks_writes(sql):
    with pytest.raises(WriteAttemptError):
        assert_select_only(sql)


# --- extraction ------------------------------------------------------------

def test_extracts_every_table(pipeline):
    names = {t["name"] for t in pipeline["schema"]["tables"]}
    assert names == {
        "customers", "user_accounts", "products", "orders", "order_items",
        "tags", "product_tags", "departments", "employees", "app_settings",
    }


def test_extracts_keys_and_indexes(pipeline):
    orders = next(t for t in pipeline["schema"]["tables"] if t["name"] == "orders")
    assert orders["primary_key"] == ["id"]
    assert {fk["referred_table"] for fk in orders["foreign_keys"]} == {"customers"}
    assert len(orders["indexes"]) == 2


# --- relationships ---------------------------------------------------------

def test_detects_junction_table(pipeline):
    assert pipeline["relations"]["junction_tables"] == ["product_tags"]
    junction_relations = [
        r for r in pipeline["relations"]["relationships"] if r["from_table"] == "product_tags"
    ]
    assert all(r["cardinality"] == "M-N" for r in junction_relations)


def test_detects_orphan_table(pipeline):
    assert "app_settings" in pipeline["relations"]["orphan_tables"]


def test_detects_cycle(pipeline):
    cycles = [set(c) for c in pipeline["relations"]["cycles"]]
    assert {"departments", "employees"} in cycles


def test_detects_implied_relation(pipeline):
    implied = [r for r in pipeline["relations"]["relationships"] if r["kind"] == "implied"]
    assert any(
        r["from_table"] == "orders"
        and r["from_columns"] == ["legacy_customer_id"]
        and r["to_table"] == "customers"
        for r in implied
    )


# --- rules -----------------------------------------------------------------

def test_reports_missing_primary_key(pipeline):
    assert [f["table"] for f in rules_for(pipeline["findings"], "no-primary-key")] == ["order_items"]


def test_reports_unindexed_foreign_key(pipeline):
    tables = {f["table"] for f in rules_for(pipeline["findings"], "fk-no-index")}
    assert "user_accounts" in tables
    assert "orders" not in tables          # orders.customer_id is indexed


def test_reports_duplicate_index(pipeline):
    assert [f["table"] for f in rules_for(pipeline["findings"], "duplicate-index")] == ["orders"]


def test_reports_plaintext_secret(pipeline):
    secrets = rules_for(pipeline["findings"], "plaintext-secret")
    assert [(f["table"], f["columns"]) for f in secrets] == [("user_accounts", ["password"])]


def test_reports_pii_columns(pipeline):
    flagged = {
        (e["table"], e["column"]): e["category"]
        for e in pipeline["findings"]["pii_inventory"]["columns"]
    }
    assert flagged[("customers", "email")] == "contact"
    assert flagged[("customers", "phone")] == "contact"
    assert flagged[("employees", "ssn")] == "identity"
    assert flagged[("employees", "salary")] == "financial"


def test_hashed_secret_is_not_flagged():
    assert classify_column("password_hash")["protected"] is True
    assert classify_column("username") is None


def test_reports_fk_type_mismatch():
    schema = {
        "tables": [
            {
                "name": "orders", "primary_key": ["id"], "indexes": [], "unique_constraints": [],
                "columns": [
                    {"name": "id", "type": "BIGINT", "nullable": False},
                    {"name": "customer_id", "type": "INTEGER", "nullable": False},
                ],
                "foreign_keys": [{
                    "name": "fk", "columns": ["customer_id"],
                    "referred_table": "customers", "referred_columns": ["id"],
                }],
            },
            {
                "name": "customers", "primary_key": ["id"], "indexes": [], "unique_constraints": [],
                "columns": [{"name": "id", "type": "BIGINT", "nullable": False}],
                "foreign_keys": [],
            },
        ]
    }
    columns = {t["name"]: {c["name"]: c for c in t["columns"]} for t in schema["tables"]}
    findings = rule_fk_type_mismatch(schema, {"relationships": []}, columns)
    assert len(findings) == 1
    assert findings[0]["severity"] == "high"
    assert findings[0]["columns"] == ["customer_id"]


# --- reporting -------------------------------------------------------------

def test_report_masks_sensitive_columns(pipeline):
    report = pipeline["report"]
    assert "salary" not in report
    assert "ssn" not in report
    assert "redacted_financial_1" in report

    # ...while the raw schema keeps the real names, for the people who need them.
    raw = json.loads((Path(os.environ["OUTPUT_DIR"]) / "schema.json").read_text(encoding="utf-8"))
    employees = next(t for t in raw["tables"] if t["name"] == "employees")
    assert "salary" in {c["name"] for c in employees["columns"]}


def test_report_without_redaction_keeps_names(pipeline):
    report = build_report(
        pipeline["schema"], pipeline["relations"], pipeline["findings"], redact=False
    )
    assert "salary" in report


def test_artefacts_written():
    output = Path(os.environ["OUTPUT_DIR"])
    for name in ["schema.json", "relations.json", "findings.json", "report.md", "erd.mmd",
                 "audit_history.json"]:
        assert (output / name).exists(), f"{name} was not written"
