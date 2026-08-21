"""Generates a large synthetic schema, to exercise the parts the demo database cannot.

The demo database has 13 tables. Chunking, the token preflight and the domain
map only start behaving interestingly in the hundreds, and no client is going to
lend us their database to test against. So this writes a schema.json and
relations.json for a database of any size, built as a set of connected
subsystems the way a real application usually is.

    python tools/generate_large_schema.py --tables 400 --output ./output/large

Then run the later stages against it:

    OUTPUT_DIR=./output/large python src/business_report.py --name "Large synthetic"
"""

import argparse
import json
import os
import random
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

SUBSYSTEMS = [
    "billing", "catalogue", "customer", "delivery", "finance", "identity",
    "inventory", "loyalty", "marketing", "messaging", "orders", "payments",
    "pricing", "reporting", "returns", "scheduling", "shipping", "support",
    "tax", "warehouse",
]

ENTITIES = [
    "record", "entry", "item", "event", "request", "profile", "setting",
    "history", "note", "attachment", "rule", "batch", "job", "status", "log",
]

COLUMN_POOL = [
    ("name", "VARCHAR(120)"), ("description", "TEXT"), ("code", "VARCHAR(40)"),
    ("amount", "NUMERIC(12, 2)"), ("quantity", "INTEGER"), ("is_active", "BOOLEAN"),
    ("started_at", "TIMESTAMP"), ("completed_at", "TIMESTAMP"),
    ("reference", "VARCHAR(64)"), ("notes", "TEXT"), ("sort_order", "INTEGER"),
]


def build(table_count, seed=7):
    random.seed(seed)

    names, owner = [], {}
    index = 0
    while len(names) < table_count:
        subsystem = SUBSYSTEMS[index % len(SUBSYSTEMS)]
        entity = ENTITIES[(index // len(SUBSYSTEMS)) % len(ENTITIES)]
        suffix = index // (len(SUBSYSTEMS) * len(ENTITIES))
        name = f"{subsystem}_{entity}" + (f"_{suffix}" if suffix else "")
        names.append(name)
        owner[name] = subsystem
        index += 1

    by_subsystem = {}
    for name in names:
        by_subsystem.setdefault(owner[name], []).append(name)

    tables = []
    for name in names:
        subsystem = owner[name]
        siblings = [s for s in by_subsystem[subsystem] if s != name]

        columns = [{
            "name": "id", "type": "BIGINT", "nullable": False,
            "default": None, "autoincrement": True, "comment": None,
        }]
        foreign_keys, indexes = [], []

        # Most tables point at one or two others in the same subsystem, which is
        # what gives the graph its clusters.
        for parent in random.sample(siblings, min(len(siblings), random.choice([0, 1, 1, 2]))):
            column = f"{parent}_id"
            columns.append({"name": column, "type": "BIGINT", "nullable": random.random() < 0.3,
                            "default": None, "autoincrement": False, "comment": None})
            foreign_keys.append({
                "name": f"fk_{name}_{parent}", "columns": [column],
                "referred_schema": "public", "referred_table": parent,
                "referred_columns": ["id"], "options": {},
            })
            if random.random() < 0.7:
                indexes.append({"name": f"ix_{name}_{column}", "columns": [column], "unique": False})

        for column_name, column_type in random.sample(COLUMN_POOL, random.randint(3, 8)):
            columns.append({"name": column_name, "type": column_type, "nullable": True,
                            "default": None, "autoincrement": False, "comment": None})

        columns.append({"name": "created_at", "type": "TIMESTAMP", "nullable": False,
                        "default": "now()", "autoincrement": False, "comment": None})

        tables.append({
            "schema": "public", "name": name,
            "comment": f"Part of the {subsystem} subsystem." if random.random() < 0.15 else None,
            "columns": columns,
            "primary_key": ["id"],
            "foreign_keys": foreign_keys,
            "indexes": indexes,
            "unique_constraints": [],
            "check_constraints": [],
            "row_count": {"value": random.choice([0, 12, 480, 9_400, 210_000]), "method": "estimate"},
        })

    # A few cross-subsystem links, so the domain map has something to draw.
    for _ in range(max(2, table_count // 40)):
        child, parent = random.sample(tables, 2)
        if owner[child["name"]] == owner[parent["name"]]:
            continue
        column = f"{parent['name']}_id"
        child["columns"].insert(1, {"name": column, "type": "BIGINT", "nullable": True,
                                    "default": None, "autoincrement": False, "comment": None})
        child["foreign_keys"].append({
            "name": f"fk_{child['name']}_{parent['name']}", "columns": [column],
            "referred_schema": "public", "referred_table": parent["name"],
            "referred_columns": ["id"], "options": {},
        })

    return {
        "source": "synthetic",
        "dialect": "postgresql",
        "extracted_at": datetime.now().isoformat(),
        "schemas": ["public"],
        "tables": tables,
        "views": [],
        "access_notes": ["Synthetic schema generated for testing - not a real database."],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate a large synthetic schema")
    parser.add_argument("--tables", type=int, default=400)
    parser.add_argument("--output", default="./output/large")
    args = parser.parse_args()

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    os.environ["OUTPUT_DIR"] = str(output)

    schema = build(args.tables)
    (output / "schema.json").write_text(json.dumps(schema, indent=2), encoding="utf-8")

    from relation_mapper import map_relations   # noqa: E402  (needs OUTPUT_DIR set first)

    relations = map_relations(schema)
    print(f"Wrote {len(schema['tables'])} tables and "
          f"{relations['declared_count']} relationships to {output}")
