"""Step 1 of the pipeline: turn a database (or a .sql file) into schema.json.

Two input modes, one output shape - everything downstream only ever sees the
canonical dict produced here, so the rest of the agent does not care whether we
talked to a real database or read a DDL script.
"""

import argparse
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path

from sqlalchemy import inspect

from audit import log_audit
from db_connector import build_readonly_engine, run_readonly_sql

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("schema-extractor")

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "./output"))
SCHEMA_FILE = OUTPUT_DIR / "schema.json"

# Schemas that belong to the database engine rather than to the application.
# A client database is rarely a single schema, so when DB_SCHEMAS is not set we
# read every application schema and skip these.
SYSTEM_SCHEMAS = {
    "postgresql": {"information_schema", "pg_catalog", "pg_toast"},
    "mysql": {"information_schema", "mysql", "performance_schema", "sys"},
    "mariadb": {"information_schema", "mysql", "performance_schema", "sys"},
    "mssql": {"sys", "information_schema", "guest", "db_owner", "db_accessadmin",
              "db_securityadmin", "db_ddladmin", "db_backupoperator", "db_datareader",
              "db_datawriter", "db_denydatareader", "db_denydatawriter"},
    "oracle": {"sys", "system", "sysaux", "outln", "xdb", "ctxsys", "mdsys"},
}


def _brief(exc):
    """First line of a driver error - the rest is SQL and a docs link nobody needs."""
    return str(exc).strip().splitlines()[0]


def _resolve_schemas(inspector, dialect, requested):
    """Which schemas to read, and a note about anything we asked for and did not get."""
    notes = []
    try:
        available = set(inspector.get_schema_names())
    except Exception as exc:
        logger.warning(f"Could not list schemas: {exc}")
        available = set()

    if requested:
        missing = [s for s in requested if available and s not in available]
        if missing:
            notes.append(
                "These schemas were requested but are not visible to this database user: "
                + ", ".join(missing)
            )
        return [s for s in requested if not available or s in available] or requested, notes

    system = SYSTEM_SCHEMAS.get(dialect, set())
    application = sorted(
        s for s in available
        if s.lower() not in system and not s.lower().startswith(("pg_toast", "pg_temp"))
    )
    if not application:
        return [inspector.default_schema_name], notes

    if len(application) > 1:
        notes.append(f"Read {len(application)} schemas: {', '.join(application)}.")
    return application, notes


def _column_dict(col):
    return {
        "name": col["name"],
        "type": str(col["type"]),
        "nullable": bool(col.get("nullable", True)),
        "default": None if col.get("default") is None else str(col.get("default")),
        "autoincrement": bool(col.get("autoincrement", False)),
        "comment": col.get("comment"),
    }


def extract_from_live_db(schemas=None, exact_counts=False):
    """Introspects a live database using read-only catalog queries."""
    engine = build_readonly_engine()
    inspector = inspect(engine)
    dialect = engine.dialect.name

    default_schema = inspector.default_schema_name
    target_schemas, access_notes = _resolve_schemas(inspector, dialect, schemas)
    logger.info(f"Introspecting {dialect} schemas: {target_schemas}")

    tables = []
    views = []
    inaccessible = []
    for schema in target_schemas:
        estimates = {} if exact_counts else _row_estimates(engine, dialect, schema)
        analyzed = {} if exact_counts else _analyzed_at(engine, dialect, schema)

        try:
            table_names = inspector.get_table_names(schema=schema)
        except Exception as exc:
            # A partially-privileged user is normal on a client engagement. Say so
            # rather than quietly producing a short report.
            logger.warning(f"Cannot list tables in schema '{schema}': {exc}")
            access_notes.append(f"Schema '{schema}' could not be listed: {_brief(exc)}")
            continue

        for table_name in table_names:
            try:
                columns = inspector.get_columns(table_name, schema=schema)
            except Exception as exc:
                logger.warning(f"Cannot read {schema}.{table_name}: {exc}")
                inaccessible.append(f"{schema}.{table_name}")
                continue

            pk = inspector.get_pk_constraint(table_name, schema=schema) or {}
            table = {
                "schema": schema,
                "name": table_name,
                "comment": (_safe_comment(inspector, table_name, schema) or {}).get("text"),
                "columns": [_column_dict(c) for c in columns],
                "primary_key": pk.get("constrained_columns") or [],
                "foreign_keys": [
                    {
                        "name": fk.get("name"),
                        "columns": fk.get("constrained_columns", []),
                        "referred_schema": fk.get("referred_schema") or default_schema,
                        "referred_table": fk.get("referred_table"),
                        "referred_columns": fk.get("referred_columns", []),
                        "options": fk.get("options", {}),
                    }
                    for fk in inspector.get_foreign_keys(table_name, schema=schema)
                ],
                "indexes": [
                    {
                        "name": ix.get("name"),
                        "columns": [c for c in ix.get("column_names", []) if c],
                        "unique": bool(ix.get("unique")),
                    }
                    for ix in inspector.get_indexes(table_name, schema=schema)
                ],
                "unique_constraints": [
                    {"name": uc.get("name"), "columns": uc.get("column_names", [])}
                    for uc in _safe(inspector.get_unique_constraints, table_name, schema)
                ],
                "check_constraints": [
                    {"name": cc.get("name"), "sqltext": str(cc.get("sqltext"))}
                    for cc in _safe(inspector.get_check_constraints, table_name, schema)
                ],
                "row_count": {"value": None, "method": "unknown",
                              "analyzed_at": None, "stale": False},
            }

            if exact_counts:
                table["row_count"] = {
                    "value": _count_rows(engine, schema, table_name),
                    "method": "exact",
                    "analyzed_at": None,
                    "stale": False,
                }
            elif table_name in estimates:
                stamp = analyzed.get(table_name)
                age_days = (datetime.now(stamp.tzinfo) - stamp).days if stamp else None
                table["row_count"] = {
                    "value": estimates[table_name],
                    "method": "estimate",
                    "analyzed_at": stamp.isoformat() if stamp else None,
                    # Unknown freshness is not treated as stale; only a timestamp
                    # we can actually read and that is old counts as out of date.
                    "stale": bool(age_days is not None and age_days > STALE_ESTIMATE_DAYS),
                }

            tables.append(table)

        for view_name in _safe_list(inspector.get_view_names, schema):
            # The stored SQL is catalog metadata like everything else here - it
            # says what the view selects, not what any row contains.
            try:
                definition = inspector.get_view_definition(view_name, schema=schema)
            except Exception as exc:
                logger.debug(f"No definition available for view {schema}.{view_name}: {exc}")
                definition = None

            views.append({
                "schema": schema,
                "name": view_name,
                "comment": (_safe_comment(inspector, view_name, schema) or {}).get("text"),
                "columns": [_column_dict(c) for c in inspector.get_columns(view_name, schema=schema)],
                "definition": definition,
                "references": _referenced_tables(definition),
                "filters": bool(definition and re.search(r"\bwhere\b", definition, re.I)),
                "aggregates": bool(definition and re.search(
                    r"\b(group\s+by|count|sum|avg|min|max)\b", definition, re.I)),
            })

    engine.dispose()

    if not tables:
        logger.warning(
            "No tables were read. Either this login cannot see them, or the schemas requested in "
            "DB_SCHEMAS do not exist. Set DB_SCHEMAS=* to read everything this login can see."
        )
        access_notes.append(
            "No tables could be read at all - the report below describes nothing. Check the "
            "database user's privileges and the DB_SCHEMAS setting before relying on this."
        )

    if inaccessible:
        access_notes.append(
            f"{len(inaccessible)} table(s) exist but could not be read with this login: "
            + ", ".join(inaccessible)
        )
    for note in access_notes:
        logger.info(f"Access note: {note}")

    return {
        "source": "live",
        "dialect": dialect,
        "extracted_at": datetime.now().isoformat(),
        "schemas": target_schemas,
        "tables": tables,
        "views": views,
        "access_notes": access_notes,
    }


def _referenced_tables(definition):
    """Table names a view's SQL reads from - enough to say what it draws on."""
    if not definition:
        return []
    names = re.findall(r"\b(?:from|join)\s+([A-Za-z_][\w.\"]*)", definition, re.I)
    cleaned = []
    for name in names:
        bare = name.replace('"', "").split(".")[-1]
        if bare.lower() not in {"select", "lateral"} and bare not in cleaned:
            cleaned.append(bare)
    return cleaned


def _safe_comment(inspector, table_name, schema):
    try:
        return inspector.get_table_comment(table_name, schema=schema)
    except Exception:
        return {}


def _safe(fn, table_name, schema):
    try:
        return fn(table_name, schema=schema) or []
    except Exception as exc:
        logger.debug(f"{fn.__name__} unsupported for {schema}.{table_name}: {exc}")
        return []


def _safe_list(fn, schema):
    try:
        return fn(schema=schema) or []
    except Exception:
        return []


# Catalog queries that report how many rows a table has *without* scanning it.
# The database maintains these numbers itself; they are approximate, and on
# Postgres they are -1 until the table has been ANALYZEd at least once.
ROW_ESTIMATE_QUERIES = {
    "postgresql": """
        SELECT c.relname AS table_name, c.reltuples::bigint AS estimate
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = :schema AND c.relkind = 'r'
    """,
    "mysql": """
        SELECT TABLE_NAME AS table_name, TABLE_ROWS AS estimate
        FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = :schema AND TABLE_TYPE = 'BASE TABLE'
    """,
}
ROW_ESTIMATE_QUERIES["mariadb"] = ROW_ESTIMATE_QUERIES["mysql"]

# When the estimate was last refreshed. An estimate nobody has updated for months
# is not a fact, and a report that prints it as one is misleading.
ANALYZED_AT_QUERIES = {
    "postgresql": """
        SELECT relname AS table_name,
               GREATEST(
                   COALESCE(last_analyze, to_timestamp(0)),
                   COALESCE(last_autoanalyze, to_timestamp(0))
               ) AS analyzed_at
        FROM pg_stat_user_tables
        WHERE schemaname = :schema
    """,
}

# Beyond this, the estimate is reported but flagged as possibly out of date.
STALE_ESTIMATE_DAYS = 30


def _analyzed_at(engine, dialect, schema):
    """When each table's statistics were last refreshed, where the engine tracks it."""
    query = ANALYZED_AT_QUERIES.get(dialect)
    if not query:
        return {}
    try:
        rows = run_readonly_sql(engine, query, {"schema": schema})
    except Exception as exc:
        logger.info(f"Statistics timestamps unavailable for schema '{schema}': {exc}")
        return {}

    timestamps = {}
    for row in rows:
        stamp = row["analyzed_at"]
        # to_timestamp(0) is the "never" sentinel from the COALESCE above.
        if stamp is not None and getattr(stamp, "year", 1970) > 1970:
            timestamps[row["table_name"]] = stamp
    return timestamps


def _row_estimates(engine, dialect, schema):
    """Approximate row counts straight from the catalog - no table scan."""
    query = ROW_ESTIMATE_QUERIES.get(dialect)
    if not query:
        logger.info(f"No row-estimate source for dialect '{dialect}'; counts will be unknown")
        return {}
    try:
        rows = run_readonly_sql(engine, query, {"schema": schema})
    except Exception as exc:
        logger.warning(f"Row estimates unavailable for schema '{schema}': {exc}")
        return {}

    estimates = {}
    for row in rows:
        estimate = row["estimate"]
        # Postgres reports -1 for a table that has never been analysed. Report
        # that as unknown rather than pretending we know it is empty.
        if estimate is None or estimate < 0:
            continue
        estimates[row["table_name"]] = int(estimate)
    return estimates


def _count_rows(engine, schema, table_name):
    qualified = f'"{schema}"."{table_name}"' if schema else f'"{table_name}"'
    try:
        rows = run_readonly_sql(engine, f"SELECT COUNT(*) AS n FROM {qualified}")
        return rows[0]["n"]
    except Exception as exc:
        logger.warning(f"Row count failed for {qualified}: {exc}")
        return None


def extract_from_ddl(ddl_path, dialect="postgres"):
    """Parses a .sql file of CREATE TABLE statements - no database involved."""
    import sqlglot
    from sqlglot import exp

    sql = Path(ddl_path).read_text(encoding="utf-8")
    statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    logger.info(f"Parsed {len(statements)} statements from {ddl_path}")

    tables = []
    for statement in statements:
        if not isinstance(statement, exp.Create) or str(statement.args.get("kind", "")).upper() != "TABLE":
            continue

        table_expr = statement.this            # exp.Schema: .this = exp.Table, .expressions = coldefs/constraints
        table_node = table_expr.this if isinstance(table_expr, exp.Schema) else table_expr
        table_name = table_node.name
        schema_name = table_node.db or ""

        columns, primary_key, foreign_keys, unique_constraints = [], [], [], []

        for coldef in table_expr.find_all(exp.ColumnDef):
            constraints = [c.kind for c in coldef.constraints]
            nullable = not any(isinstance(k, exp.NotNullColumnConstraint) for k in constraints)
            if any(isinstance(k, exp.PrimaryKeyColumnConstraint) for k in constraints):
                primary_key.append(coldef.name)
                nullable = False
            if any(isinstance(k, exp.UniqueColumnConstraint) for k in constraints):
                unique_constraints.append({"name": None, "columns": [coldef.name]})
            default = next(
                (k.this.sql(dialect=dialect) for k in constraints
                 if isinstance(k, exp.DefaultColumnConstraint) and k.this is not None),
                None,
            )
            columns.append({
                "name": coldef.name,
                "type": coldef.args["kind"].sql(dialect=dialect) if coldef.args.get("kind") else "UNKNOWN",
                "nullable": nullable,
                "default": default,
                "autoincrement": any(
                    isinstance(k, (exp.GeneratedAsIdentityColumnConstraint, exp.AutoIncrementColumnConstraint))
                    for k in constraints
                ),
                "comment": None,
            })
            for constraint in constraints:
                if isinstance(constraint, exp.Reference):
                    foreign_keys.append(_reference_to_fk([coldef.name], constraint, schema_name))

        # Table-level constraints: PRIMARY KEY (...), FOREIGN KEY (...) REFERENCES ...
        for pk in table_expr.find_all(exp.PrimaryKey):
            for col in pk.expressions:
                if col.name not in primary_key:
                    primary_key.append(col.name)
        for fk in table_expr.find_all(exp.ForeignKey):
            reference = fk.args.get("reference")
            if reference is None:
                continue
            foreign_keys.append(
                _reference_to_fk([c.name for c in fk.expressions], reference, schema_name)
            )

        tables.append({
            "schema": schema_name,
            "name": table_name,
            "comment": None,
            "columns": columns,
            "primary_key": primary_key,
            "foreign_keys": foreign_keys,
            "indexes": [],
            "unique_constraints": unique_constraints,
            "check_constraints": [],
            "row_count": {"value": None, "method": "unavailable",
                          "analyzed_at": None, "stale": False},
        })

    _attach_standalone_indexes(statements, tables, exp)

    return {
        "source": "ddl",
        "dialect": dialect,
        "extracted_at": datetime.now().isoformat(),
        "schemas": sorted({t["schema"] for t in tables}),
        "tables": tables,
        "views": [],
        "access_notes": ["Read from a DDL file, so this reflects the file rather than a live database."],
    }


def _reference_to_fk(columns, reference, schema_name):
    """Normalises a sqlglot REFERENCES node into our foreign_keys shape."""
    from sqlglot import exp

    target = reference.this                    # exp.Schema (table + cols) or exp.Table
    table_node = target.this if isinstance(target, exp.Schema) else target
    referred_columns = (
        [c.name for c in target.expressions] if isinstance(target, exp.Schema) else []
    )
    return {
        "name": None,
        "columns": columns,
        "referred_schema": getattr(table_node, "db", "") or schema_name,
        "referred_table": getattr(table_node, "name", str(table_node)),
        "referred_columns": referred_columns,
        "options": {},
    }


def _attach_standalone_indexes(statements, tables, exp):
    """CREATE INDEX ... ON table (cols) arrives as its own top-level statement."""
    for statement in statements:
        if not isinstance(statement, exp.Create) or str(statement.args.get("kind", "")).upper() != "INDEX":
            continue
        index = statement.this
        target = index.args.get("table") if hasattr(index, "args") else None
        target_name = target.name if target is not None else None
        table = next((t for t in tables if t["name"] == target_name), None)
        if table is None:
            continue
        table["indexes"].append({
            "name": index.this.name if getattr(index, "this", None) is not None else None,
            "columns": [c.name for c in index.find_all(exp.Column)],
            "unique": bool(statement.args.get("unique")),
        })


def extract(mode=None, exact_counts=None):
    mode = (mode or os.getenv("INPUT_MODE", "live")).lower()
    if mode == "ddl":
        schema = extract_from_ddl(
            os.getenv("DDL_FILE", "./sample/sample_schema.sql"),
            os.getenv("DDL_DIALECT", "postgres"),
        )
    else:
        schemas = [s.strip() for s in os.getenv("DB_SCHEMAS", "").split(",") if s.strip()] or None
        if schemas == ["*"]:
            schemas = None   # every application schema this login can see
        if exact_counts is None:
            exact_counts = os.getenv("EXACT_ROW_COUNTS", "false").lower() == "true"
        schema = extract_from_live_db(schemas, exact_counts)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    SCHEMA_FILE.write_text(json.dumps(schema, indent=2), encoding="utf-8")
    logger.info(f"Wrote {len(schema['tables'])} tables to {SCHEMA_FILE}")
    log_audit("schema_extractor", "extracted", {
        "mode": mode, "tables": len(schema["tables"]), "views": len(schema["views"])
    })
    return schema


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Extract a database schema into schema.json")
    parser.add_argument("--mode", choices=["live", "ddl"], help="Override INPUT_MODE")
    parser.add_argument(
        "--exact-counts",
        action="store_true",
        help="Run SELECT COUNT(*) per table instead of using catalog estimates",
    )
    args = parser.parse_args()
    extract(args.mode, args.exact_counts or None)
