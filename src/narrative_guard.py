"""Checks the analysis against the real database before anyone reads it.

The analysis stage is the only part of this project that can be creatively wrong, and
its output goes to a client. So nothing it produces is trusted: this module takes the
narrative and the facts, and verifies that everything it named actually exists.

Three checks:

1.  **Does it exist?** Every table the model named is looked up in the schema.
    Anything unrecognised is removed from the structured lists and recorded, so the
    report can say the analysis referred to something not in this database rather than
    printing an invented table as if it were real.

2.  **Are the lifecycle states real?** This is the one the data profile makes possible,
    and the most important. When the analysis says an order moves through
    pending -> shipped -> delivered, those states are checked against the values the
    profiler actually found in that column. A plausible invented state - `refunded` in
    a system that has no refunds - is exactly the failure this report cannot afford,
    and it is the kind a reader has no way to catch.

3.  **Was anything left out?** Tables the analysis never mentioned are reported,
    because a silent omission on a handover document is as misleading as an invention.
"""

import logging
import re

logger = logging.getLogger("narrative-guard")

# Words that look like identifiers in prose but are ordinary English or ours.
PROSE_ALLOWLIST = {
    "read_only", "read-only", "primary_key", "foreign_key", "created_at", "updated_at",
    "e_g", "i_e", "one_to_many", "many_to_many", "one_to_one",
}


def _known_names(schema):
    tables = {t["name"] for t in schema["tables"]}
    columns = {c["name"] for t in schema["tables"] for c in t["columns"]}
    views = {v["name"] for v in schema.get("views", [])}
    return tables, columns, views


def _suspect_prose_terms(texts, known):
    """Identifier-looking words in free text that match nothing in the database."""
    suspects = set()
    for text in texts:
        for token in re.findall(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b", text or ""):
            if token not in known and token not in PROSE_ALLOWLIST:
                suspects.add(token)
    return sorted(suspects)


def _profiled_values(profile, table, column):
    """The values the profiler actually saw, or None if it never looked."""
    if not profile:
        return None
    facts = ((profile.get("tables") or {}).get(table) or {}).get("columns") or {}
    entry = facts.get(column)
    if not entry or not entry.get("values"):
        return None
    return {str(v["value"]).strip().lower(): str(v["value"]) for v in entry["values"]}


def _check_lifecycles(entities, schema, profile, report):
    """Strip any lifecycle state the data does not actually contain."""
    columns_by_table = {
        t["name"]: {c["name"] for c in t["columns"]} for t in schema["tables"]
    }
    clean = []

    for entity in entities:
        table = entity.get("table")
        column = entity.get("lifecycle_column") or ""
        states = entity.get("lifecycle_states") or []

        if not states:
            clean.append(entity)
            continue

        # A lifecycle attributed to a column that does not exist is dropped whole.
        if column and column not in columns_by_table.get(table, set()):
            report["invented_lifecycle_columns"].append(f"{table}.{column}")
            clean.append({**entity, "lifecycle_states": [], "lifecycle_column": "",
                          "lifecycle_verified": False})
            continue

        known = _profiled_values(profile, table, column)
        if known is None:
            # Nothing to check against - keep it, but never claim it was verified.
            clean.append({**entity, "lifecycle_verified": False})
            continue

        kept, invented = [], []
        for state in states:
            match = known.get(str(state).strip().lower())
            if match is None:
                invented.append(state)
            else:
                # Use the client's own spelling, not the model's tidied-up version.
                kept.append(match)

        if invented:
            report["invented_lifecycle_states"].extend(
                f"{table}.{column}={s}" for s in invented
            )
        report["lifecycles_verified"] += 1
        clean.append({**entity, "lifecycle_states": kept, "lifecycle_verified": True})

    return clean


def verify(narrative, schema, profile=None):
    """Returns the narrative with unverifiable claims removed, plus a verdict."""
    tables, columns, views = _known_names(schema)
    known_everything = tables | columns | views

    invented = set()
    mentioned = set()
    report = {
        "invented_lifecycle_states": [],
        "invented_lifecycle_columns": [],
        "lifecycles_verified": 0,
    }

    def real_tables(names, where):
        real = [n for n in names or [] if n in tables]
        invented.update(n for n in names or [] if n not in tables)
        mentioned.update(real)
        return real

    # --- domains -----------------------------------------------------------
    # A table belongs to exactly one business area. The model sometimes mentions
    # the same table from two angles - orders shows up under "Orders and
    # fulfilment" and again under "Legacy 2019 data" because a handful of orders
    # carry an old reference - and without this it would render as a member of
    # whichever domain happened to be listed last, which is arbitrary and wrong.
    claimed = set()
    clean_domains = []
    for domain in narrative.get("domains", []):
        # real_tables() already records anything not a real table as invented;
        # this only handles a real table claimed by an earlier domain too.
        real = real_tables(domain.get("tables"), "domain")
        first_claim = [t for t in real if t not in claimed]
        claimed.update(first_claim)
        if first_claim:
            clean_domains.append({**domain, "tables": first_claim})

    # --- entities ----------------------------------------------------------
    clean_entities = []
    for entity in narrative.get("entities", []):
        if entity.get("table") in tables:
            mentioned.add(entity["table"])
            clean_entities.append(entity)
        else:
            invented.add(entity.get("table"))
    clean_entities = _check_lifecycles(clean_entities, schema, profile, report)

    # --- glossary ----------------------------------------------------------
    clean_glossary = {}
    for name, entry in (narrative.get("glossary") or {}).items():
        if name in tables:
            clean_glossary[name] = entry
            mentioned.add(name)
        else:
            invented.add(name)

    # --- processes ---------------------------------------------------------
    clean_processes = [
        {**process, "tables": real_tables(process.get("tables"), "process")}
        for process in narrative.get("processes", [])
    ]

    # --- activity ----------------------------------------------------------
    activity = dict(narrative.get("activity") or {})

    # --- prose -------------------------------------------------------------
    prose = [narrative.get("system_summary", ""), narrative.get("business_model", "")]
    prose += [d.get("description", "") for d in clean_domains]
    prose += [e.get("purpose", "") for e in clean_glossary.values()]
    for entity in clean_entities:
        prose += [entity.get("represents", ""), entity.get("lifecycle_note", ""),
                  entity.get("volume_note", "")]
    for process in clean_processes:
        prose += [process.get("name", ""), process.get("description", ""),
                  process.get("evidence", "")]
        prose += process.get("steps", [])
    for actor in narrative.get("actors", []):
        prose += [actor.get("description", ""), actor.get("evidence", "")]
    for term in narrative.get("terms", []):
        prose += [term.get("meaning", "")]
    prose += [activity.get("summary", "")]
    prose += [q.get("question", "") for q in narrative.get("open_questions", [])]
    prose += [q.get("why", "") for q in narrative.get("open_questions", [])]

    invented.discard(None)
    verification = {
        "invented_references": sorted(invented),
        "suspect_prose_terms": _suspect_prose_terms(prose, known_everything),
        "tables_not_described": sorted(tables - mentioned),
        "tables_total": len(tables),
        "tables_described": len(mentioned),
        "lifecycles_verified": report["lifecycles_verified"],
        "invented_lifecycle_states": sorted(set(report["invented_lifecycle_states"])),
        "invented_lifecycle_columns": sorted(set(report["invented_lifecycle_columns"])),
        "profile_available": bool(profile),
        "passed": not invented and not report["invented_lifecycle_states"]
        and not report["invented_lifecycle_columns"],
    }

    if invented:
        logger.warning(
            f"Removed {len(invented)} reference(s) to things that do not exist in the "
            "database: " + ", ".join(sorted(invented))
        )
    if verification["invented_lifecycle_states"]:
        logger.warning(
            f"Removed {len(verification['invented_lifecycle_states'])} lifecycle state(s) "
            "that do not appear in the data: "
            + ", ".join(verification["invented_lifecycle_states"])
        )
    if verification["invented_lifecycle_columns"]:
        logger.warning(
            "Dropped lifecycle(s) attributed to columns that do not exist: "
            + ", ".join(verification["invented_lifecycle_columns"])
        )
    if verification["tables_not_described"]:
        logger.warning(
            f"{len(verification['tables_not_described'])} table(s) were not described and "
            "will be listed as undescribed"
        )
    if verification["suspect_prose_terms"]:
        logger.info(
            "Terms in the narrative text that match nothing in the database: "
            + ", ".join(verification["suspect_prose_terms"])
        )
    if not profile:
        logger.info("No data profile available, so no lifecycle state could be verified")

    return {
        **narrative,
        "domains": clean_domains,
        "entities": clean_entities,
        "glossary": clean_glossary,
        "processes": clean_processes,
        "activity": activity,
        "verification": verification,
    }
