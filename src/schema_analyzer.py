"""Step 3b: schema.json + relations.json -> findings.json.

The rule engine. Every check is a small function that takes the schema (and the
relation map) and returns findings. Nothing here is a judgement call by a model:
each finding is reproducible, and each one says what it found, why it matters,
and what to do about it.

Adding a rule = writing a function and appending it to RULES.
"""

import argparse
import json
import logging
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from audit import log_audit
from pii_classifier import build_inventory

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("schema-analyzer")

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "./output"))
SCHEMA_FILE = OUTPUT_DIR / "schema.json"
RELATIONS_FILE = OUTPUT_DIR / "relations.json"
FINDINGS_FILE = OUTPUT_DIR / "findings.json"

SEVERITY_ORDER = ["high", "medium", "low", "info"]

WIDE_TABLE_COLUMNS = 40
TIMESTAMP_COLUMNS = {"created_at", "updated_at", "created_on", "updated_on",
                     "inserted_at", "modified_at"}


def _finding(rule, severity, message, why, suggestion, table=None, columns=None):
    return {
        "rule": rule,
        "severity": severity,
        "table": table,
        "columns": columns or [],
        "message": message,
        "why": why,
        "suggestion": suggestion,
    }


def _base_type(sql_type):
    """`VARCHAR(40)` -> `varchar`; `NUMERIC(12, 2)` -> `numeric`."""
    return re.split(r"[( ]", str(sql_type).strip().lower())[0]


def _column_index(schema):
    return {
        table["name"]: {col["name"]: col for col in table["columns"]}
        for table in schema["tables"]
    }


def _indexed_column_sets(table):
    """Column prefixes any index can serve, plus the primary key."""
    covered = set()
    if table["primary_key"]:
        covered.add(table["primary_key"][0])
        covered.add(tuple(table["primary_key"]))
    for index in table.get("indexes", []):
        if index.get("columns"):
            covered.add(index["columns"][0])
            covered.add(tuple(index["columns"]))
    for uc in table.get("unique_constraints", []):
        if uc.get("columns"):
            covered.add(uc["columns"][0])
            covered.add(tuple(uc["columns"]))
    return covered


# --------------------------------------------------------------------------
# Rules
# --------------------------------------------------------------------------

def rule_no_primary_key(schema, relations, columns):
    findings = []
    for table in schema["tables"]:
        if not table["primary_key"]:
            findings.append(_finding(
                "no-primary-key", "high", table=table["name"],
                message=f"Table '{table['name']}' has no primary key.",
                why="Without a primary key there is no reliable way to address a single row: "
                    "updates and deletes can hit duplicates, most ORMs refuse to map the table, "
                    "and logical replication cannot track changes.",
                suggestion="Add a primary key - either a natural key that is genuinely unique, "
                           "or a surrogate identity column.",
            ))
    return findings


def rule_fk_type_mismatch(schema, relations, columns):
    findings = []
    for table in schema["tables"]:
        for fk in table["foreign_keys"]:
            target_columns = columns.get(fk["referred_table"], {})
            for child, parent in zip(fk["columns"], fk["referred_columns"]):
                child_col = columns[table["name"]].get(child)
                parent_col = target_columns.get(parent)
                if not child_col or not parent_col:
                    continue

                child_type, parent_type = child_col["type"], parent_col["type"]
                if child_type == parent_type:
                    continue

                same_family = _base_type(child_type) == _base_type(parent_type)
                findings.append(_finding(
                    "fk-type-mismatch", "medium" if same_family else "high",
                    table=table["name"], columns=[child],
                    message=f"{table['name']}.{child} is {child_type} but references "
                            f"{fk['referred_table']}.{parent} which is {parent_type}.",
                    why="Mismatched key types force an implicit cast on every join, which can stop "
                        "the index being used, and the narrower side will overflow first - the "
                        "child column runs out of range while the parent keeps growing.",
                    suggestion=f"Widen {table['name']}.{child} to {parent_type} so both sides "
                               "of the relationship are the same type.",
                ))
    return findings


def rule_fk_without_index(schema, relations, columns):
    findings = []
    for table in schema["tables"]:
        covered = _indexed_column_sets(table)
        for fk in table["foreign_keys"]:
            fk_columns = fk["columns"]
            if not fk_columns:
                continue
            if fk_columns[0] in covered or tuple(fk_columns) in covered:
                continue
            findings.append(_finding(
                "fk-no-index", "medium", table=table["name"], columns=fk_columns,
                message=f"Foreign key {table['name']}.{', '.join(fk_columns)} -> "
                        f"{fk['referred_table']} has no supporting index.",
                why="Every join across this relationship scans the whole child table, and so does "
                    "the parent side of any DELETE or UPDATE of the referenced key - the database "
                    "must check the child table for references and has no index to do it with.",
                suggestion=f"CREATE INDEX ON {table['name']} ({', '.join(fk_columns)});",
            ))
    return findings


def rule_nullable_foreign_key(schema, relations, columns):
    findings = []
    for table in schema["tables"]:
        for fk in table["foreign_keys"]:
            nullable = [c for c in fk["columns"] if columns[table["name"]].get(c, {}).get("nullable")]
            if not nullable:
                continue
            findings.append(_finding(
                "nullable-fk", "low", table=table["name"], columns=nullable,
                message=f"{table['name']}.{', '.join(nullable)} references "
                        f"{fk['referred_table']} but is nullable.",
                why="A nullable foreign key means the relationship is optional. That is often "
                    "intended, but when it is not, NULL becomes a second meaning for 'missing' "
                    "that every query has to handle.",
                suggestion="If the relationship is genuinely required, add NOT NULL. If it is "
                           "optional, document what a NULL means here.",
            ))
    return findings


def rule_implied_foreign_key(schema, relations, columns):
    findings = []
    for relation in relations["relationships"]:
        if relation["kind"] != "implied":
            continue
        column = relation["from_columns"][0]
        findings.append(_finding(
            "implied-fk", "medium", table=relation["from_table"], columns=[column],
            message=f"{relation['from_table']}.{column} looks like a reference to "
                    f"{relation['to_table']}.{', '.join(relation['to_columns'])}, "
                    "but no foreign key constraint exists "
                    f"(confidence: {relation['confidence']}).",
            why="The relationship is real in the application but invisible to the database, so "
                "nothing stops a row pointing at a parent that was deleted or never existed. "
                "Orphan rows accumulate silently.",
            suggestion=f"Check for existing orphans, then add: ALTER TABLE {relation['from_table']} "
                       f"ADD FOREIGN KEY ({column}) REFERENCES {relation['to_table']}"
                       f"({', '.join(relation['to_columns'])});",
        ))
    return findings


def rule_fk_cycle(schema, relations, columns):
    findings = []
    for cycle in relations["cycles"]:
        findings.append(_finding(
            "fk-cycle", "medium", table=cycle[0],
            message="Foreign key cycle: " + " -> ".join(cycle),
            why="Circular references make inserts order-dependent - neither row can be created "
                "first without a nullable column or a deferred constraint - and they complicate "
                "deletes, test fixtures and data migrations.",
            suggestion="Keep the cycle only if it is deliberate (a manager pointer is a common "
                       "example). Make one side nullable or DEFERRABLE, or move the link into a "
                       "separate table.",
        ))
    return findings


def rule_orphan_table(schema, relations, columns):
    return [
        _finding(
            "orphan-table", "info", table=name,
            message=f"Table '{name}' has no declared relationships in or out.",
            why="Either it is genuinely standalone (settings, lookups, logs) or it is connected "
                "to the rest of the model only in application code, with nothing enforcing it.",
            suggestion="Confirm it is meant to stand alone; if it is not, add the missing "
                       "foreign keys.",
        )
        for name in relations["orphan_tables"]
    ]


def rule_duplicate_index(schema, relations, columns):
    findings = []
    for table in schema["tables"]:
        seen = {}
        for index in table.get("indexes", []):
            key = tuple(index.get("columns", []))
            if not key:
                continue
            if key in seen:
                findings.append(_finding(
                    "duplicate-index", "low", table=table["name"], columns=list(key),
                    message=f"Indexes '{seen[key]}' and '{index['name']}' on "
                            f"{table['name']} cover the same columns "
                            f"({', '.join(key)}).",
                    why="A redundant index costs disk, is maintained on every insert, update and "
                        "delete, and gives the planner nothing the first index did not.",
                    suggestion=f"DROP INDEX {index['name']};",
                ))
            else:
                seen[key] = index["name"]
    return findings


def _naming_style(name):
    if re.search(r"[A-Z]", name) and "_" not in name:
        return "camelCase"
    if re.search(r"[A-Z]", name):
        return "mixed"
    return "snake_case"


def rule_naming_drift(schema, relations, columns):
    styles = Counter()
    for table in schema["tables"]:
        styles[_naming_style(table["name"])] += 1
        for column in table["columns"]:
            styles[_naming_style(column["name"])] += 1

    if not styles:
        return []
    dominant, _ = styles.most_common(1)[0]

    findings = []
    for table in schema["tables"]:
        odd = [c["name"] for c in table["columns"] if _naming_style(c["name"]) != dominant]
        if _naming_style(table["name"]) != dominant:
            odd.insert(0, f"(table name) {table['name']}")
        if not odd:
            continue
        findings.append(_finding(
            "naming-drift", "low", table=table["name"], columns=odd,
            message=f"{table['name']} does not follow the dominant '{dominant}' naming style: "
                    f"{', '.join(odd)}.",
            why="Mixed naming forces every query and every generated model to remember which "
                "identifiers need quoting, and it is a permanent source of small bugs.",
            suggestion=f"Rename to {dominant}, or record the exception if the name is fixed by "
                       "an external system.",
        ))
    return findings


def rule_wide_table(schema, relations, columns):
    return [
        _finding(
            "wide-table", "low", table=table["name"],
            message=f"Table '{table['name']}' has {len(table['columns'])} columns.",
            why="A table this wide is usually several entities that were never separated, or a "
                "landing table that outlived its import. Reads pull far more data than they need.",
            suggestion="Split the distinct entities into their own tables, or keep it but mark it "
                       "explicitly as a staging table.",
        )
        for table in schema["tables"]
        if len(table["columns"]) > WIDE_TABLE_COLUMNS
    ]


def rule_missing_timestamps(schema, relations, columns):
    findings = []
    for table in schema["tables"]:
        names = {c["name"].lower() for c in table["columns"]}
        if names & TIMESTAMP_COLUMNS:
            continue
        findings.append(_finding(
            "no-timestamps", "info", table=table["name"],
            message=f"Table '{table['name']}' has no created_at / updated_at column.",
            why="Without timestamps there is no way to tell when a row appeared or last changed, "
                "which makes incremental syncs, debugging and any audit question much harder.",
            suggestion="Add created_at and updated_at with database defaults.",
        ))
    return findings


def rule_unbounded_text(schema, relations, columns):
    findings = []
    for table in schema["tables"]:
        unbounded = [
            c["name"] for c in table["columns"]
            if _base_type(c["type"]) in {"text", "clob", "longtext", "ntext"}
        ]
        if not unbounded:
            continue
        findings.append(_finding(
            "unbounded-text", "info", table=table["name"], columns=unbounded,
            message=f"{table['name']} stores {', '.join(unbounded)} as unbounded text.",
            why="Fine for genuine free text. When the value actually has a known maximum, an "
                "unbounded type moves validation entirely into application code, where it is "
                "easy to forget.",
            suggestion="Use a bounded type or a CHECK constraint where a maximum length exists.",
        ))
    return findings


def rule_plaintext_secret(schema, relations, columns):
    findings = []
    for entry in build_inventory(schema)["columns"]:
        if entry["category"] != "secret" or entry["protected"]:
            continue
        findings.append(_finding(
            "plaintext-secret", "high", table=entry["table"], columns=[entry["column"]],
            message=f"{entry['table']}.{entry['column']} looks like a credential stored in a "
                    "readable column.",
            why="Anything readable in the database is readable to every backup, replica, dump and "
                "support query. Credentials should never be recoverable from storage.",
            suggestion="Store a strong one-way hash (name it *_hash), or keep the secret in a "
                       "vault and reference it.",
        ))
    return findings


def rule_pii_column(schema, relations, columns):
    findings = []
    for entry in build_inventory(schema)["columns"]:
        if entry["category"] in {"secret", "name"}:
            continue
        findings.append(_finding(
            "pii-column", "medium", table=entry["table"], columns=[entry["column"]],
            message=f"{entry['table']}.{entry['column']} looks like {entry['category']} personal "
                    f"data (confidence: {entry['confidence']}).",
            why="Personal data carries obligations regardless of where it sits: a named owner, a "
                "retention period, restricted access, and a plan for deletion requests.",
            suggestion="Confirm the classification, restrict who can read the column, and record "
                       "its retention rule.",
        ))
    return findings


RULES = [
    rule_no_primary_key,
    rule_fk_type_mismatch,
    rule_plaintext_secret,
    rule_fk_without_index,
    rule_implied_foreign_key,
    rule_fk_cycle,
    rule_pii_column,
    rule_nullable_foreign_key,
    rule_duplicate_index,
    rule_naming_drift,
    rule_wide_table,
    rule_missing_timestamps,
    rule_unbounded_text,
    rule_orphan_table,
]


def analyze(schema=None, relations=None):
    schema = schema or json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    relations = relations or json.loads(RELATIONS_FILE.read_text(encoding="utf-8"))
    columns = _column_index(schema)

    findings = []
    for rule in RULES:
        try:
            findings.extend(rule(schema, relations, columns))
        except Exception as exc:
            logger.error(f"Rule {rule.__name__} failed: {exc}")

    findings.sort(key=lambda f: (SEVERITY_ORDER.index(f["severity"]), f["rule"], f["table"] or ""))
    summary = Counter(f["severity"] for f in findings)

    result = {
        "generated_at": datetime.now().isoformat(),
        "table_count": len(schema["tables"]),
        "finding_count": len(findings),
        "summary": {level: summary.get(level, 0) for level in SEVERITY_ORDER},
        "by_rule": dict(Counter(f["rule"] for f in findings)),
        "findings": findings,
        "pii_inventory": build_inventory(schema),
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    FINDINGS_FILE.write_text(json.dumps(result, indent=2), encoding="utf-8")

    logger.info(
        f"{len(findings)} finding(s): " +
        ", ".join(f"{result['summary'][level]} {level}" for level in SEVERITY_ORDER)
    )
    log_audit("schema_analyzer", "analyzed", {
        "findings": len(findings), "summary": result["summary"]
    })
    return result


if __name__ == "__main__":
    argparse.ArgumentParser(description="Run the rule engine over schema.json").parse_args()
    analyze()
