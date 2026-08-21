"""Step 2 of the pipeline: schema.json -> relations.json.

Turns the flat table inventory into a graph and reads the shape of that graph:
which tables point at which, how many rows on each side, which tables are pure
join tables, which are isolated, and where the graph loops back on itself.

It also guesses at relationships nobody declared - a `customer_id` column with
no foreign key behind it is still a relationship, just one the database is not
enforcing.
"""

import argparse
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path

from audit import log_audit

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("relation-mapper")

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "./output"))
SCHEMA_FILE = OUTPUT_DIR / "schema.json"
RELATIONS_FILE = OUTPUT_DIR / "relations.json"
ERD_FILE = OUTPUT_DIR / "erd.mmd"

# Columns whose "_id" suffix means nothing - never treat these as a relationship.
NON_RELATIONAL_ID_COLUMNS = {"id", "uuid", "guid", "external_id", "correlation_id", "request_id"}

# How many columns to draw per entity in the ERD before it stops being readable.
ERD_COLUMN_LIMIT = 12


def _unique_column_sets(table):
    """Every column set the database guarantees to be unique."""
    sets = []
    if table["primary_key"]:
        sets.append(tuple(table["primary_key"]))
    for uc in table.get("unique_constraints", []):
        if uc.get("columns"):
            sets.append(tuple(uc["columns"]))
    for ix in table.get("indexes", []):
        if ix.get("unique") and ix.get("columns"):
            sets.append(tuple(ix["columns"]))
    return {tuple(sorted(s)) for s in sets}


def _cardinality(source_table, fk_columns):
    """1-1 when the child side is unique, otherwise 1-N."""
    return "1-1" if tuple(sorted(fk_columns)) in _unique_column_sets(source_table) else "1-N"


def _is_junction(table):
    """A table that exists only to join two others: two FKs, and the PK is exactly them."""
    fks = table["foreign_keys"]
    if len(fks) != 2:
        return False
    fk_columns = sorted({c for fk in fks for c in fk["columns"]})
    return bool(table["primary_key"]) and sorted(table["primary_key"]) == fk_columns


def _candidate_targets(column_name):
    """Table names a column like `legacy_customer_id` might be pointing at.

    Tries the whole stem first, then drops leading words, so `legacy_customer_id`
    resolves to `customer` / `customers` after `legacy_customer` finds nothing.
    """
    if not column_name.lower().endswith("_id"):
        return []
    stem = column_name[:-3].lower()
    if not stem:
        return []

    parts = stem.split("_")
    candidates = []
    for start in range(len(parts)):
        base = "_".join(parts[start:])
        candidates.extend([base, f"{base}s", f"{base}es"])
        if base.endswith("y"):
            candidates.append(f"{base[:-1]}ies")
        if base.endswith("s"):
            candidates.append(base[:-1])
    return candidates


def _find_implied_relations(tables, declared_pairs, display):
    """Columns that look like foreign keys but have no constraint behind them."""
    by_name = {t["name"].lower(): t for t in tables}
    implied = []

    for table in tables:
        source = display[(table["schema"], table["name"])]
        constrained = {c for fk in table["foreign_keys"] for c in fk["columns"]}
        for column in table["columns"]:
            name = column["name"]
            if name in constrained or name.lower() in NON_RELATIONAL_ID_COLUMNS:
                continue

            for candidate in _candidate_targets(name):
                target = by_name.get(candidate)
                if target is None or target["name"] == table["name"]:
                    continue
                if not target["primary_key"]:
                    continue
                target_name = display[(target["schema"], target["name"])]
                if (source, name, target_name) in declared_pairs:
                    continue

                # Whole stem matching a table name is a strong signal; a match
                # only after dropping a prefix is weaker but still worth raising.
                stem = name[:-3].lower()
                confidence = "high" if candidate.startswith(stem[:max(len(stem) - 2, 1)]) else "medium"

                implied.append({
                    "from_table": source,
                    "from_columns": [name],
                    "to_table": target_name,
                    "to_columns": target["primary_key"],
                    "constraint": None,
                    "kind": "implied",
                    "cardinality": _cardinality(table, [name]),
                    "confidence": confidence,
                })
                break

    return implied


def _find_cycles(edges):
    """Simple cycles in the declared-FK graph, self-references excluded."""
    graph = {}
    for source, target in edges:
        if source != target:
            graph.setdefault(source, set()).add(target)

    cycles = []
    seen = set()

    def walk(node, path, visiting):
        for neighbour in sorted(graph.get(node, ())):
            if neighbour in visiting:
                cycle = path[path.index(neighbour):]
                key = frozenset(cycle)
                if key not in seen:
                    seen.add(key)
                    cycles.append(cycle + [neighbour])
                continue
            walk(neighbour, path + [neighbour], visiting | {neighbour})

    for start in sorted(graph):
        walk(start, [start], {start})

    return cycles


def _mermaid_type(sql_type):
    """Mermaid attribute types have to be a single bare word."""
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", str(sql_type)).strip("_").lower()
    return cleaned or "unknown"


def _mermaid_identifier(name):
    """Entity and attribute names Mermaid will accept: word characters, not digit-initial."""
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", str(name)).strip("_")
    if not cleaned:
        return "unnamed"
    return f"c_{cleaned}" if cleaned[0].isdigit() else cleaned


def build_erd(tables, relationships, display=None):
    """Renders a Mermaid erDiagram - readable in GitHub, the dashboard, or a PR."""
    lines = ["erDiagram"]

    for table in sorted(tables, key=lambda t: t["name"]):
        fk_columns = {c for fk in table["foreign_keys"] for c in fk["columns"]}
        label = (display or {}).get((table["schema"], table["name"]), table["name"])
        lines.append(f"    {_mermaid_identifier(label)} {{")
        for column in table["columns"][:ERD_COLUMN_LIMIT]:
            marker = ""
            if column["name"] in table["primary_key"]:
                marker = " PK"
            elif column["name"] in fk_columns:
                marker = " FK"
            lines.append(
                f"        {_mermaid_type(column['type'])} "
                f"{_mermaid_identifier(column['name'])}{marker}"
            )
        hidden = len(table["columns"]) - ERD_COLUMN_LIMIT
        if hidden > 0:
            lines.append(f"        string plus_{hidden}_more_columns")
        lines.append("    }")

    for relation in relationships:
        child = "||" if relation["cardinality"] == "1-1" else "o{"
        connector = ".." if relation["kind"] == "implied" else "--"
        label = ",".join(relation["from_columns"])
        if relation["kind"] == "implied":
            label += " (implied)"
        lines.append(
            f"    {_mermaid_identifier(relation['to_table'])} ||{connector}{child} "
            f"{_mermaid_identifier(relation['from_table'])} : \"{label}\""
        )

    return "\n".join(lines) + "\n"


def _display_names(tables):
    """One label per table, qualified only where a bare name would be ambiguous.

    Two schemas can both hold a table called `users`. Keying anything by bare
    name would silently merge them, so those - and only those - get their schema
    prefix; everything else stays readable.
    """
    counts = {}
    for table in tables:
        counts[table["name"]] = counts.get(table["name"], 0) + 1

    duplicated = {name for name, count in counts.items() if count > 1}
    if duplicated:
        logger.warning(
            "The same table name appears in more than one schema, so these are shown with "
            "their schema: " + ", ".join(sorted(duplicated))
        )

    return {
        (table["schema"], table["name"]):
            f"{table['schema']}.{table['name']}" if table["name"] in duplicated else table["name"]
        for table in tables
    }


def map_relations(schema=None):
    schema = schema or json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    tables = schema["tables"]

    display = _display_names(tables)
    by_key = {(t["schema"], t["name"]): t for t in tables}
    by_bare_name = {}
    for table in tables:
        by_bare_name.setdefault(table["name"], []).append(table)

    def resolve(referred_schema, referred_table):
        """The table an FK points at - exact schema match first, then by name."""
        if (referred_schema, referred_table) in by_key:
            return by_key[(referred_schema, referred_table)]
        candidates = by_bare_name.get(referred_table, [])
        return candidates[0] if len(candidates) == 1 else None

    relationships = []
    declared_pairs = set()
    for table in tables:
        source = display[(table["schema"], table["name"])]
        for fk in table["foreign_keys"]:
            target = resolve(fk.get("referred_schema"), fk["referred_table"])
            if target is None:
                logger.warning(
                    f"{source}.{fk['columns']} references {fk['referred_table']}, which is "
                    "outside the introspected schemas or ambiguous across them"
                )
                target_name = fk["referred_table"]
            else:
                target_name = display[(target["schema"], target["name"])]

            relationships.append({
                "from_table": source,
                "from_columns": fk["columns"],
                "to_table": target_name,
                "to_columns": fk["referred_columns"],
                "constraint": fk["name"],
                "kind": "declared",
                "cardinality": _cardinality(table, fk["columns"]),
                "confidence": "certain",
            })
            for column in fk["columns"]:
                declared_pairs.add((source, column, target_name))

    implied = _find_implied_relations(tables, declared_pairs, display)
    relationships.extend(implied)

    junctions = [display[(t["schema"], t["name"])] for t in tables if _is_junction(t)]
    for relation in relationships:
        if relation["from_table"] in junctions and relation["kind"] == "declared":
            relation["cardinality"] = "M-N"

    declared_edges = [
        (r["from_table"], r["to_table"]) for r in relationships if r["kind"] == "declared"
    ]
    connected = {t for edge in declared_edges for t in edge}

    in_degree, out_degree = {}, {}
    for source, target in declared_edges:
        out_degree[source] = out_degree.get(source, 0) + 1
        in_degree[target] = in_degree.get(target, 0) + 1

    relations = {
        "generated_at": datetime.now().isoformat(),
        "table_count": len(tables),
        "relationships": relationships,
        "declared_count": len(relationships) - len(implied),
        "implied_count": len(implied),
        "junction_tables": junctions,
        "orphan_tables": sorted(
            display[(t["schema"], t["name"])] for t in tables
            if display[(t["schema"], t["name"])] not in connected
        ),
        "self_references": sorted({s for s, t in declared_edges if s == t}),
        "cycles": _find_cycles(declared_edges),
        "hubs": sorted(
            (
                {
                    "table": name,
                    "referenced_by": in_degree.get(name, 0),
                    "references": out_degree.get(name, 0),
                }
                for name in sorted(connected)
            ),
            key=lambda h: (h["referenced_by"] + h["references"]),
            reverse=True,
        )[:5],
        "erd_mermaid": build_erd(tables, relationships, display),
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    RELATIONS_FILE.write_text(json.dumps(relations, indent=2), encoding="utf-8")
    ERD_FILE.write_text(relations["erd_mermaid"], encoding="utf-8")

    logger.info(
        f"{relations['declared_count']} declared and {relations['implied_count']} implied "
        f"relationships, {len(junctions)} junction table(s), {len(relations['cycles'])} cycle(s)"
    )
    log_audit("relation_mapper", "mapped", {
        "declared": relations["declared_count"],
        "implied": relations["implied_count"],
        "cycles": len(relations["cycles"]),
        "orphans": len(relations["orphan_tables"]),
    })
    return relations


if __name__ == "__main__":
    argparse.ArgumentParser(description="Build relations.json from schema.json").parse_args()
    map_relations()
