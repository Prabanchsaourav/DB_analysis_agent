"""Step 3: read what the data actually says, in aggregate only.

Structure tells you a table is called `orders` and has a `status` column. It cannot
tell you that status takes five values, that four fifths of orders end up `paid`, that
the first one was created in 2019 and the last one yesterday. That is the difference
between describing a schema and understanding a business, so this stage goes and asks.

What it reads, and nothing else:

* how many rows, and how many of them are null per column;
* how many distinct values a column holds;
* for a column with few enough distinct values, **the values themselves and their
  frequencies** - this is where the client's own vocabulary lives: order states, user
  roles, payment methods, categories;
* for dates, the first and last one, and the spread of rows per year;
* for numbers, the smallest, largest and mean.

What it never reads: individual records. There is no `SELECT *` here and no row is
ever fetched whole. A column whose *name* is classified as sensitive by
pii_classifier gets counted but never sampled - we report that an email column exists
and is 98% populated, never an address.

The cardinality gate is the other half of that protection. Values are only listed when
a column has at most `PROFILE_MAX_DISTINCT` of them, which is the signature of a
controlled vocabulary rather than free text. A `notes` column in a table of 50,000
rows has 50,000 distinct values and is never sampled.

Every query goes through `run_readonly_sql`, so the read-only guard applies to all of
it. Anything that fails - a permission error, an exotic type, a column whose name
trips the guard - is recorded as a skip with its reason and the run carries on.

    python src/data_profiler.py            # -> output/profile.json
"""

import json
import logging
import os
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from audit import log_audit
from db_connector import WriteAttemptError, build_readonly_engine, run_readonly_sql
from pii_classifier import classify_column

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logger = logging.getLogger("data-profiler")

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "./output"))
SCHEMA_FILE = OUTPUT_DIR / "schema.json"
PROFILE_FILE = OUTPUT_DIR / "profile.json"

DEFAULTS = {
    "PROFILE_MAX_TABLES": 200,
    "PROFILE_MAX_COLUMNS": 60,
    "PROFILE_MAX_DISTINCT": 25,
    "PROFILE_TOP_VALUES": 15,
    "PROFILE_MAX_ROWS": 5_000_000,
    "PROFILE_LOOKUP_MAX_ROWS": 50,
    "PROFILE_TIMEOUT_SECONDS": 30,
    "PROFILE_VALUE_MAX_CHARS": 80,
}

# Name-based classification cannot know that a column called `value` holds an email
# address. So before any value list is kept, the values themselves are sniffed, and
# the whole column is withheld if any of them looks personal. Cheap, and it catches
# the case pii_classifier structurally cannot.
VALUE_PII_PATTERNS = (
    ("an email address", re.compile(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", re.I)),
    ("a phone number", re.compile(r"(?:\+\d[\d\s().-]{7,}|\b\d{10,}\b)")),
    ("a payment card number", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("an IP address", re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")),
)

# Identifiers are not vocabulary. Listing the values of a primary or foreign key
# tells a business analyst nothing and costs tokens, so keys get counted and ranged
# but never enumerated.
# The `_` prefix wildcard applies only to the key suffixes that really do appear that
# way (customer_id, row_uuid). Extending it to `login` would swallow `last_login`,
# which is a timestamp, not an identifier.
IDENTIFIER_NAME = re.compile(
    r"^(?:(?:.*_)?(?:id|uuid|guid)|username|user_name|login|handle)$", re.I)

# Which aggregates make sense for a column, from its declared type. Deliberately
# coarse - we only need to know the shape, and every dialect spells its types
# differently.
TYPE_KINDS = (
    ("temporal", r"date|time|year"),
    ("numeric", r"int|numeric|decimal|real|double|float|money|serial|number"),
    ("boolean", r"bool"),
    ("opaque", r"json|jsonb|blob|bytea|binary|array|geometry|xml|vector"),
    ("text", r"char|text|string|enum|uuid|clob"),
)

# Year extraction is the one genuinely useful temporal breakdown, and the one thing
# every dialect spells differently. Where we do not know the dialect we skip it
# rather than guess.
YEAR_EXPR = {
    "postgresql": "EXTRACT(YEAR FROM {col})",
    "mysql": "YEAR({col})",
    "mariadb": "YEAR({col})",
    "mssql": "YEAR({col})",
    "oracle": "EXTRACT(YEAR FROM {col})",
    "sqlite": "strftime('%Y', {col})",
}

IDENTIFIER_QUOTES = {
    "mysql": ("`", "`"),
    "mariadb": ("`", "`"),
    "mssql": ("[", "]"),
}


def _setting(name):
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return DEFAULTS[name]
    try:
        return int(raw)
    except ValueError:
        logger.warning(f"{name}={raw!r} is not a number; using {DEFAULTS[name]}")
        return DEFAULTS[name]


def _quote(identifier, dialect):
    """Quote one identifier for this dialect, rejecting anything that could break out."""
    if '"' in identifier or "`" in identifier or "]" in identifier or "\x00" in identifier:
        raise ValueError(f"Refusing to quote suspicious identifier {identifier!r}")
    start, end = IDENTIFIER_QUOTES.get(dialect, ('"', '"'))
    return f"{start}{identifier}{end}"


def _qualified(table, dialect):
    parts = [table["schema"], table["name"]] if table.get("schema") else [table["name"]]
    return ".".join(_quote(p, dialect) for p in parts)


def _kind(column):
    """temporal / numeric / boolean / text / opaque, from the declared type."""
    declared = str(column.get("type", "")).lower()
    for kind, pattern in TYPE_KINDS:
        if re.search(pattern, declared):
            return kind
    return "text"


def _jsonable(value, max_chars):
    """Coerce a driver value into something json.dump can write."""
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, str) and len(value) > max_chars:
            return value[:max_chars] + "..."
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(value))} bytes>"
    text = str(value)
    return text[:max_chars] + "..." if len(text) > max_chars else text


def _connect_args(dialect, seconds):
    """A per-statement timeout, set on the driver rather than in SQL."""
    if seconds <= 0:
        return {}
    if dialect == "postgresql":
        return {"options": f"-c statement_timeout={seconds * 1000}"}
    if dialect in ("mysql", "mariadb"):
        return {"read_timeout": seconds}
    return {}


# ---------------------------------------------------------------------------
# Per-table profiling
# ---------------------------------------------------------------------------

def _looks_personal(values):
    """The reason to withhold these values, or None if they look impersonal."""
    for value in values:
        if not isinstance(value, str):
            continue
        for reason, pattern in VALUE_PII_PATTERNS:
            if pattern.search(value):
                return f"a sampled value looks like {reason}"
    return None


def _plan_columns(table, limits):
    """Decide what to ask about each column before touching the database."""
    keys = set(table.get("primary_key") or [])
    keys.update(c for fk in table.get("foreign_keys", []) for c in fk["columns"])

    plans = []
    for column in table["columns"][:limits["max_columns"]]:
        pii = classify_column(column["name"])
        kind = _kind(column)
        is_identifier = (
            column["name"] in keys
            or column.get("autoincrement")
            or bool(IDENTIFIER_NAME.fullmatch(column["name"]))
        )
        plans.append({
            "name": column["name"],
            "kind": kind,
            "pii": pii,
            "identifier": is_identifier,
            # A sensitive column is counted, never characterised. That means no value
            # list, but also no min/max and no year breakdown - the earliest and
            # latest date_of_birth in a table is personal information, and a
            # breakdown of birth years even more so.
            "may_list_values": (
                pii is None and not is_identifier
                and kind in ("text", "numeric", "boolean")
            ),
            "wants_distinct": kind in ("text", "numeric", "boolean"),
            "wants_range": pii is None and kind in ("temporal", "numeric"),
            "wants_years": pii is None and kind == "temporal",
        })
    return plans


def _aggregate_row(engine, table, plans, dialect, row_cap):
    """One scan per table: row count, null counts, distinct counts, min/max/avg.

    Returned as a dict of alias -> value. Aliases are generated, never client
    identifiers, so nothing here depends on how the client named things.
    """
    qualified = _qualified(table, dialect)
    selects = ["COUNT(*) AS n_rows"]
    aliases = {}

    for index, plan in enumerate(plans):
        try:
            column = _quote(plan["name"], dialect)
        except ValueError as exc:
            plan["skipped"] = str(exc)
            continue

        selects.append(f"COUNT({column}) AS c{index}")
        aliases[f"c{index}"] = (index, "non_null")

        # COUNT(DISTINCT) is the expensive one, so it is skipped on huge tables.
        if plan["wants_distinct"] and not row_cap:
            selects.append(f"COUNT(DISTINCT {column}) AS d{index}")
            aliases[f"d{index}"] = (index, "distinct")

        if plan["wants_range"]:
            selects.append(f"MIN({column}) AS mn{index}")
            selects.append(f"MAX({column}) AS mx{index}")
            aliases[f"mn{index}"] = (index, "min")
            aliases[f"mx{index}"] = (index, "max")
            if plan["kind"] == "numeric":
                selects.append(f"AVG({column}) AS av{index}")
                aliases[f"av{index}"] = (index, "avg")

    sql = f"SELECT {', '.join(selects)} FROM {qualified}"
    rows = run_readonly_sql(engine, sql)
    return rows[0], aliases


def _value_counts(engine, table, column_name, dialect, top_values):
    """The distinct values of one low-cardinality column, commonest first."""
    qualified = _qualified(table, dialect)
    column = _quote(column_name, dialect)
    sql = (f"SELECT {column} AS value, COUNT(*) AS n FROM {qualified} "
           f"GROUP BY {column} ORDER BY n DESC, value ASC")
    rows = run_readonly_sql(engine, sql)
    return rows[:top_values]


def _year_counts(engine, table, column_name, dialect, top_values):
    """Rows per calendar year - what a BA reads as 'when was this system busy'."""
    expression = YEAR_EXPR.get(dialect)
    if not expression:
        return None
    qualified = _qualified(table, dialect)
    column = _quote(column_name, dialect)
    rendered = expression.format(col=column)
    sql = (f"SELECT {rendered} AS year, COUNT(*) AS n FROM {qualified} "
           f"WHERE {column} IS NOT NULL GROUP BY {rendered} ORDER BY year")
    return run_readonly_sql(engine, sql)[: top_values * 4]


def _vocabulary_gate(distinct, n_rows, limits):
    """None when these values are worth listing, else the reason they are not.

    A vocabulary is a small set of values that *repeats*. When every row holds a
    different value the column is an identifier or free text, whatever it is called -
    except in a small lookup table, where one row per value is exactly what a
    reference list looks like and the values are the most useful thing in it.
    """
    if distinct <= 0:
        return "no non-null values"
    if distinct > limits["max_distinct"]:
        return (f"{distinct} distinct values, over PROFILE_MAX_DISTINCT "
                f"({limits['max_distinct']}) - free text rather than a vocabulary")
    if distinct >= n_rows > limits["lookup_max_rows"]:
        return "every row holds a different value - an identifier or free text"
    return None


def _profile_table(engine, table, dialect, limits, counters):
    """Everything we can say about one table without reading a record."""
    plans = _plan_columns(table, limits)
    estimate = (table.get("row_count") or {}).get("value")
    row_cap = estimate is not None and estimate > limits["max_rows"]
    if row_cap:
        logger.info(
            f"{table['name']}: ~{estimate:,} rows is over PROFILE_MAX_ROWS "
            f"({limits['max_rows']:,}); skipping distinct counts and value lists"
        )

    try:
        aggregate, aliases = _aggregate_row(engine, table, plans, dialect, row_cap)
        counters["queries"] += 1
    except (WriteAttemptError, ValueError) as exc:
        return {"error": f"could not be profiled: {exc}"}
    except Exception as exc:
        return {"error": f"aggregate query failed: {type(exc).__name__}: {exc}"}

    n_rows = int(aggregate.get("n_rows") or 0)
    gathered = {index: {} for index, _ in enumerate(plans)}
    for alias, (index, field) in aliases.items():
        gathered[index][field] = aggregate.get(alias)

    columns = {}
    for index, plan in enumerate(plans):
        if plan.get("skipped"):
            columns[plan["name"]] = {"profiled": False, "reason": plan["skipped"]}
            continue

        facts = gathered.get(index, {})
        entry = {"kind": plan["kind"], "profiled": True}

        non_null = facts.get("non_null")
        if non_null is not None:
            entry["nulls"] = n_rows - int(non_null)
            entry["null_rate"] = round(1 - (int(non_null) / n_rows), 4) if n_rows else None

        distinct = facts.get("distinct")
        if distinct is not None:
            entry["distinct"] = int(distinct)

        for field in ("min", "max", "avg"):
            if facts.get(field) is not None:
                entry[field] = _jsonable(facts[field], limits["value_chars"])

        if plan["pii"]:
            entry["values_withheld"] = "column name classified as sensitive"
            entry["pii_category"] = plan["pii"]["category"]
        elif plan["identifier"]:
            entry["values_withheld"] = "identifier, not vocabulary"
        elif row_cap:
            entry["values_withheld"] = "table over PROFILE_MAX_ROWS"
        elif plan["may_list_values"] and distinct is not None:
            entry["values_withheld"] = _vocabulary_gate(int(distinct), n_rows, limits)
            if entry["values_withheld"] is None:
                del entry["values_withheld"]
                try:
                    rows = _value_counts(engine, table, plan["name"], dialect,
                                         limits["top_values"])
                    counters["queries"] += 1
                    values = [
                        {"value": _jsonable(r["value"], limits["value_chars"]),
                         "count": int(r["n"])}
                        for r in rows
                    ]
                    personal = _looks_personal([v["value"] for v in values])
                    if personal:
                        entry["values_withheld"] = personal
                        counters["sniffed_out"] += 1
                        logger.info(
                            f"{table['name']}.{plan['name']}: values withheld - {personal}"
                        )
                    else:
                        entry["values"] = values
                except Exception as exc:
                    entry["values_withheld"] = f"query failed: {type(exc).__name__}"

        if plan["wants_years"] and not row_cap and entry.get("max") is not None:
            try:
                years = _year_counts(engine, table, plan["name"], dialect,
                                     limits["top_values"])
                if years is not None:
                    counters["queries"] += 1
                    entry["rows_per_year"] = {
                        str(int(float(r["year"]))): int(r["n"])
                        for r in years if r["year"] is not None
                    }
            except Exception as exc:
                logger.debug(f"{table['name']}.{plan['name']}: year breakdown failed: {exc}")

        columns[plan["name"]] = entry

    result = {
        "rows": n_rows,
        "row_count_method": "exact",
        "columns": columns,
    }
    if len(table["columns"]) > limits["max_columns"]:
        result["columns_not_profiled"] = [
            c["name"] for c in table["columns"][limits["max_columns"]:]
        ]
    return result


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def profile(schema=None, engine=None):
    """Profiles every readable table and writes profile.json. None when unavailable."""
    schema = schema or json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))

    if os.getenv("ENABLE_PROFILING", "true").lower() != "true":
        logger.info("Profiling disabled (ENABLE_PROFILING=false); continuing on structure alone")
        return None

    if schema.get("source") != "live":
        logger.info(
            f"Schema came from '{schema.get('source')}', not a live database, so there is no "
            "data to profile; continuing on structure alone"
        )
        return None

    limits = {
        "max_tables": _setting("PROFILE_MAX_TABLES"),
        "max_columns": _setting("PROFILE_MAX_COLUMNS"),
        "max_distinct": _setting("PROFILE_MAX_DISTINCT"),
        "top_values": _setting("PROFILE_TOP_VALUES"),
        "max_rows": _setting("PROFILE_MAX_ROWS"),
        "lookup_max_rows": _setting("PROFILE_LOOKUP_MAX_ROWS"),
        "value_chars": _setting("PROFILE_VALUE_MAX_CHARS"),
    }
    timeout = _setting("PROFILE_TIMEOUT_SECONDS")
    dialect = schema.get("dialect", "")
    skip_names = {
        n.strip() for n in os.getenv("PROFILE_SKIP_TABLES", "").split(",") if n.strip()
    }

    owns_engine = engine is None
    if owns_engine:
        try:
            engine = build_readonly_engine(
                connect_args=_connect_args(dialect, timeout)
            )
        except Exception as exc:
            logger.warning(f"Cannot profile - no read-only connection: {exc}")
            return None

    tables, skipped = {}, []
    counters = {"queries": 0, "sniffed_out": 0}

    try:
        for table in schema["tables"]:
            name = table["name"]
            if name in skip_names:
                skipped.append({"table": name, "reason": "listed in PROFILE_SKIP_TABLES"})
                continue
            if len(tables) >= limits["max_tables"]:
                skipped.append({"table": name, "reason": "over PROFILE_MAX_TABLES"})
                continue

            result = _profile_table(engine, table, dialect, limits, counters)
            if "error" in result:
                skipped.append({"table": name, "reason": result["error"]})
                logger.warning(f"{name}: {result['error']}")
                continue
            tables[name] = result
            logger.info(
                f"{name}: {result['rows']:,} rows, "
                f"{sum(1 for c in result['columns'].values() if c.get('values'))} "
                "column(s) with a listed vocabulary"
            )
    finally:
        if owns_engine:
            engine.dispose()

    vocab_columns = sum(
        1 for t in tables.values() for c in t["columns"].values() if c.get("values")
    )
    withheld = sum(
        1 for t in tables.values() for c in t["columns"].values()
        if c.get("pii_category")
    )

    result = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(),
        "dialect": dialect,
        "settings": {**limits, "timeout_seconds": timeout},
        "table_count": len(tables),
        "queries_run": counters["queries"],
        "vocabulary_columns": vocab_columns,
        "sensitive_columns_withheld": withheld,
        "values_withheld_by_content": counters["sniffed_out"],
        "tables": tables,
        "skipped_tables": skipped,
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    PROFILE_FILE.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")

    logger.info(
        f"Profiled {len(tables)} table(s) in {counters['queries']} query(ies): "
        f"{vocab_columns} column vocabularies found, {withheld} sensitive column(s) "
        f"counted but not sampled, {counters['sniffed_out']} more withheld on content, "
        f"{len(skipped)} table(s) skipped"
    )
    log_audit("data_profiler", "profiled", {
        "tables": len(tables),
        "queries": counters["queries"],
        "vocabulary_columns": vocab_columns,
        "sensitive_columns_withheld": withheld,
        "values_withheld_by_content": counters["sniffed_out"],
        "skipped": len(skipped),
    })
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s - %(levelname)s - %(message)s")
    if profile() is None:
        raise SystemExit("Profiling did not run - see the log above for why.")
