"""Checks the model's output against the real schema before anyone reads it.

The interpretation stage is the only part of this project that can be creatively
wrong, and its output goes to a client. So nothing it produces is trusted: this
module takes the narrative and the facts, and verifies that every table the
model named actually exists.

Anything unrecognised is removed from the structured lists and recorded, so the
report can say "the interpretation referred to something that is not in this
database" instead of printing an invented table as if it were real.

It also reports coverage - tables the model never mentioned - because a silent
omission is as misleading as an invention on a handover document.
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


def verify(narrative, schema):
    """Returns the narrative with unverifiable references removed, plus a verdict."""
    tables, columns, views = _known_names(schema)
    known_everything = tables | columns | views

    invented = set()
    mentioned = set()

    # --- domains -----------------------------------------------------------
    clean_domains = []
    for domain in narrative["domains"]:
        real = [t for t in domain["tables"] if t in tables]
        invented.update(t for t in domain["tables"] if t not in tables)
        mentioned.update(real)
        if real:
            clean_domains.append({**domain, "tables": real})
        else:
            invented.update(domain["tables"])

    # --- glossary ----------------------------------------------------------
    clean_glossary = {}
    for name, entry in narrative["glossary"].items():
        if name in tables:
            clean_glossary[name] = entry
            mentioned.add(name)
        else:
            invented.add(name)

    # --- risks -------------------------------------------------------------
    clean_risks = []
    for risk in narrative["risks"]:
        real = [t for t in risk["tables"] if t in tables]
        invented.update(t for t in risk["tables"] if t not in tables)
        clean_risks.append({**risk, "tables": real})

    # --- prose -------------------------------------------------------------
    prose = [narrative["system_summary"]]
    prose += [d["description"] for d in clean_domains]
    prose += [e["purpose"] for e in clean_glossary.values()]
    prose += [r["title"] for r in clean_risks]
    prose += [r["business_impact"] for r in clean_risks]
    prose += [r["evidence"] for r in clean_risks]
    prose += narrative["unknowns"]
    prose += [q["question"] for q in narrative["open_questions"]]
    prose += [q["why"] for q in narrative["open_questions"]]

    verification = {
        "invented_references": sorted(invented),
        "suspect_prose_terms": _suspect_prose_terms(prose, known_everything),
        "tables_not_described": sorted(tables - mentioned),
        "tables_total": len(tables),
        "tables_described": len(mentioned),
        "passed": not invented,
    }

    if invented:
        logger.warning(
            f"Removed {len(invented)} reference(s) to things that do not exist in the database: "
            + ", ".join(sorted(invented))
        )
    if verification["tables_not_described"]:
        logger.warning(
            f"{len(verification['tables_not_described'])} table(s) were not described by the "
            "interpretation and will be listed as undescribed"
        )
    if verification["suspect_prose_terms"]:
        logger.info(
            "Terms in the narrative text that match nothing in the database: "
            + ", ".join(verification["suspect_prose_terms"])
        )

    return {
        **narrative,
        "domains": clean_domains,
        "glossary": clean_glossary,
        "risks": clean_risks,
        "verification": verification,
    }
