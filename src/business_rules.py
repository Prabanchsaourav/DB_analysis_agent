"""Turns the schema into business statements, with no model involved.

A table listing is a DBA artefact. What a business analyst needs is what the
system lets people do and what rules it enforces - and a schema states a lot of
that outright, if you read it as rules rather than as storage:

    a required foreign key      -> "every order must belong to a customer"
    a nullable one              -> "an order may optionally reference a promotion"
    a unique constraint         -> "no two customers can share an email address"
    a 1-1 link                  -> "a customer has at most one profile"
    a junction table            -> "products and tags relate many to many"
    a self-reference            -> "categories can be nested inside categories"
    a NOT NULL column           -> "a product cannot be recorded without a price"
    a default on a status field -> "new orders start as 'pending'"

None of that needs interpretation, so it works with no API key and never varies
between runs. The model, when it is available, adds what this cannot: what the
system is *for*, what to call each area, and which rules actually matter.

Two rules govern the wording, both learned the hard way from a review that
caught real errors:

* **Name the column and the role.** Two tables are often connected more than
  once - an employee belongs to a department, and an employee manages
  departments - and a sentence that mentions neither the column nor the role is
  ambiguous at best. Where the link is through an oddly-named column, saying
  only "an order references a customer" can be flatly untrue of the column the
  reader assumes.
* **Say only what the schema guarantees.** "No key identifies this row" is a
  fact. "Rows cannot be corrected safely" is a guess about the application. The
  first belongs in the rules; the second belongs in the questions.
"""

import re

# Words that are plumbing rather than business facts - never worth a sentence.
TECHNICAL_COLUMNS = {
    "id", "uuid", "guid", "created_at", "updated_at", "created_on", "updated_on",
    "inserted_at", "modified_at", "deleted_at", "version", "row_version",
}

STATUS_COLUMNS = {"status", "state", "stage", "phase", "type", "kind", "category", "level"}

AUDIT_COLUMNS = {"created_at", "updated_at", "created_on", "updated_on",
                 "inserted_at", "modified_at"}

# Comments that describe a policy rather than a structure. Worth asking about,
# because a note is only true on the day it was written.
POLICY_HINTS = re.compile(
    r"never|dormant|deprecat|obsolete|legacy|one-off|do not|don't|no longer|temporar",
    re.I,
)


def humanise(name):
    """`order_items` -> `order items`, `productName` -> `product name`."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(name)).replace("_", " ")
    return re.sub(r"\s+", " ", spaced).strip().lower()


def singular(name):
    """Rough, and good enough for a sentence: `categories` -> `category`."""
    word = humanise(name)
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("ses", "xes", "zes", "ches", "shes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


# "a user account", not "an user account" - the article follows the sound, not
# the letter, and client-facing sentences should not read as machine output.
CONSONANT_SOUND = ("user", "uni", "use", "usu", "util", "euro", "one", "once", "ubiq")
VOWEL_SOUND = ("hour", "honest", "honour", "heir")


def a(word):
    """`a customer`, `an order`, `a user account`, `an hour`."""
    lower = word.lower()
    if lower.startswith(VOWEL_SOUND):
        return f"an {word}"
    if lower.startswith(CONSONANT_SOUND):
        return f"a {word}"
    return f"an {word}" if lower[:1] in "aeiou" else f"a {word}"


def A(word):
    """Sentence-initial form of the above."""
    return a(word).capitalize()


def _by_name(schema):
    return {t["name"]: t for t in schema["tables"]}


def _column(table, name):
    return next((c for c in table["columns"] if c["name"] == name), None)


def _is_required(table, columns):
    return all(not (_column(table, name) or {"nullable": True})["nullable"] for name in columns)


# ---------------------------------------------------------------------------
# Naming the link
# ---------------------------------------------------------------------------

def role_of(columns, target_table):
    """What this foreign key *means*, when the column name says more than the target.

    `customer_id -> customers` adds nothing, so there is no role. But
    `manager_id -> employees` means "manager", and `approved_by -> employees`
    means "approved by" - and a sentence that omits that is describing a
    different relationship from the one in the database.
    """
    if len(columns) != 1:
        return None
    stem = re.sub(r"[_\s]*id$", "", columns[0], flags=re.I)
    if not stem:
        return None
    role = humanise(stem)
    return None if role in {humanise(target_table), singular(target_table)} else role


def _link_phrase(role):
    """How to word the role: a noun ('manager') or a verb ('approved by')."""
    if role and role.endswith(" by"):
        return {"kind": "verb", "verb": role[:-3]}
    return {"kind": "noun", "noun": role} if role else {"kind": "plain"}


def _ambiguous_pairs(relations):
    """Table pairs joined more than once - there, the column must always be named."""
    seen, repeated = set(), set()
    for relation in relations["relationships"]:
        pair = tuple(sorted((relation["from_table"], relation["to_table"])))
        if pair in seen:
            repeated.add(pair)
        seen.add(pair)
    return repeated


def _via(relation, ambiguous):
    """`(via departments.manager_id)`, but only where it is needed to disambiguate."""
    pair = tuple(sorted((relation["from_table"], relation["to_table"])))
    if pair not in ambiguous:
        return ""
    return f" (via {relation['from_table']}.{', '.join(relation['from_columns'])})"


# ---------------------------------------------------------------------------
# What the system supports
# ---------------------------------------------------------------------------

def capabilities(schema, relations):
    """Sentences describing what the system can hold and do."""
    tables = _by_name(schema)
    ambiguous = _ambiguous_pairs(relations)
    statements = []

    for relation in relations["relationships"]:
        if relation["kind"] != "declared":
            continue          # inferred links are listed separately, as assumptions

        parent = tables.get(relation["to_table"])
        child = tables.get(relation["from_table"])
        if not parent or not child:
            continue

        parent_name = singular(parent["name"])
        child_name = singular(child["name"])
        child_plural = humanise(child["name"])
        required = _is_required(child, relation["from_columns"])
        role = role_of(relation["from_columns"], parent["name"])
        phrase = _link_phrase(role)
        via = _via(relation, ambiguous)

        if relation["from_table"] == relation["to_table"]:
            text = (f"{A(parent_name)} can be nested inside another {parent_name}, "
                    f"so they form a hierarchy{via}.")
        elif relation["cardinality"] == "M-N":
            continue          # handled once below, from the junction table
        elif phrase["kind"] == "verb":
            optional = "" if required else ", though it does not have to"
            text = (f"{A(child_name)} can record which {parent_name} {phrase['verb']} it"
                    f"{optional}, and the same {parent_name} can appear on many "
                    f"{child_plural}{via}.")
        elif phrase["kind"] == "noun":
            optional = "" if required else ", but does not have to"
            text = (f"{A(child_name)} can name one {parent_name} as its {phrase['noun']}"
                    f"{optional}, and one {parent_name} can be the {phrase['noun']} of many "
                    f"{child_plural}{via}.")
        elif relation["cardinality"] == "1-1":
            text = f"{A(parent_name)} can have at most one {child_name}{via}."
        else:
            optional = "" if required else (
                f", and {a(child_name)} does not have to be linked to one")
            text = f"{A(parent_name)} can have many {child_plural}{optional}{via}."

        statements.append({"text": text, "tables": [parent["name"], child["name"]]})

    for junction in relations["junction_tables"]:
        table = tables.get(junction)
        if not table or len(table["foreign_keys"]) != 2:
            continue
        left, right = (fk["referred_table"] for fk in table["foreign_keys"])
        statements.append({
            "text": f"Any {singular(left)} can be linked to any number of "
                    f"{humanise(right)}, and the other way round.",
            "tables": [junction, left, right],
        })

    seen, unique = set(), []
    for statement in statements:
        if statement["text"] not in seen:
            seen.add(statement["text"])
            unique.append(statement)
    return unique


# ---------------------------------------------------------------------------
# Rules the database enforces
# ---------------------------------------------------------------------------

def rules_by_entity(schema, relations):
    """Per table, the rules the database itself will not let anyone break."""
    ambiguous = _ambiguous_pairs(relations)
    parents = {}
    for relation in relations["relationships"]:
        if relation["kind"] == "declared":
            parents.setdefault(relation["from_table"], []).append(relation)

    entities = []
    for table in sorted(schema["tables"], key=lambda t: t["name"]):
        name = singular(table["name"])
        rules = []

        for relation in parents.get(table["name"], []):
            if relation["from_table"] == relation["to_table"]:
                continue
            required = _is_required(table, relation["from_columns"])
            parent = singular(relation["to_table"])
            phrase = _link_phrase(role_of(relation["from_columns"], relation["to_table"]))
            via = _via(relation, ambiguous)

            if phrase["kind"] == "verb":
                rules.append(
                    f"Every {name} records which {parent} {phrase['verb']} it{via}." if required
                    else f"{A(name)} may record which {parent} {phrase['verb']} it, but does "
                         f"not have to{via}."
                )
            elif phrase["kind"] == "noun":
                rules.append(
                    f"Every {name} must name {a(parent)} as its {phrase['noun']}{via}."
                    if required else
                    f"{A(name)} may name {a(parent)} as its {phrase['noun']}, but does not "
                    f"have to{via}."
                )
            else:
                rules.append(
                    f"Every {name} must belong to {a(parent)}{via}." if required
                    else f"{A(name)} may be linked to {a(parent)}, but does not have to be{via}."
                )

        mandatory = [
            humanise(c["name"]) for c in table["columns"]
            if not c["nullable"]
            and c["name"].lower() not in TECHNICAL_COLUMNS
            and c["name"] not in table["primary_key"]
            and c["name"] not in {col for fk in table["foreign_keys"] for col in fk["columns"]}
        ]
        if mandatory:
            rules.append(f"{A(name)} cannot be recorded without: {', '.join(mandatory)}.")

        unique_sets = [uc["columns"] for uc in table.get("unique_constraints", []) if uc.get("columns")]
        unique_sets += [ix["columns"] for ix in table.get("indexes", [])
                        if ix.get("unique") and ix.get("columns")]
        for columns in {tuple(c) for c in unique_sets}:
            if list(columns) == table["primary_key"]:
                continue
            fields = ", ".join(humanise(c) for c in columns)
            rules.append(
                f"No two {humanise(table['name'])} can share the same {fields}."
                if len(columns) == 1 else
                f"No two {humanise(table['name'])} can share the same combination of {fields}."
            )

        for column in table["columns"]:
            if column["name"].lower() in STATUS_COLUMNS and column.get("default"):
                default = re.sub(r"::.*$", "", str(column["default"])).strip("'\" ")
                rules.append(f"A new {name} starts with {a(humanise(column['name']))} of "
                             f"'{default}'. The database does not restrict what other values "
                             "are allowed.")

        if not {c["name"].lower() for c in table["columns"]} & AUDIT_COLUMNS:
            rules.append(f"There is no record of when {a(name)} was created or last changed.")

        if not table["primary_key"]:
            # What the schema guarantees, and nothing beyond it. The operational
            # consequence is a question for the client, not a statement of fact.
            rules.append(f"The database defines no key that identifies a single {name}, so one "
                         "row cannot be addressed on its own.")

        if rules:
            entities.append({
                "table": table["name"],
                "label": humanise(table["name"]).title(),
                "rows": (table.get("row_count") or {}).get("value"),
                "rules": rules,
            })

    return entities


def unenforced_links(schema, relations):
    """Relationships that exist by naming only - and exactly which column carries them."""
    links = []
    for relation in relations["relationships"]:
        if relation["kind"] != "implied":
            continue
        column = ", ".join(relation["from_columns"])
        parent = singular(relation["to_table"])
        role = role_of(relation["from_columns"], relation["to_table"])
        links.append({
            "text": f"{relation['from_table']}.{column} looks like a reference to "
                    f"{relation['to_table']}"
                    + (f" (recording {a(role)})" if role else "")
                    + f", but no foreign key stands behind it. Nothing stops the value naming "
                      f"{a(parent)} that was deleted or never existed.",
            "tables": [relation["from_table"], relation["to_table"]],
        })
    return links


# ---------------------------------------------------------------------------
# Cycles - whose consequences depend on whether the links are optional
# ---------------------------------------------------------------------------

def cycle_statements(schema, relations):
    """Circular references, described accurately for the nullability involved."""
    tables = _by_name(schema)
    statements = []

    for cycle in relations["cycles"]:
        members = list(dict.fromkeys(cycle))
        required_links = []
        for child_name in members:
            child = tables.get(child_name)
            if not child:
                continue
            for fk in child["foreign_keys"]:
                if fk["referred_table"] in members and fk["referred_table"] != child_name:
                    required_links.append(_is_required(child, fk["columns"]))

        # Optional on either side and the cycle is a modelling detail, not a
        # chicken-and-egg problem: one row is created, the other links back.
        all_required = bool(required_links) and all(required_links)
        names = " and ".join(humanise(m) for m in members)
        statements.append({
            "tables": members,
            "all_required": all_required,
            "text": (
                f"{names.capitalize()} each reference the other. Both links are required, so "
                "neither row can be created before the other unless the constraint is deferred."
                if all_required else
                f"{names.capitalize()} each reference the other, but the connecting fields are "
                "optional, so either can be created first and linked afterwards."
            ),
        })
    return statements


# ---------------------------------------------------------------------------
# Questions for the client
# ---------------------------------------------------------------------------

def client_questions(schema, relations):
    """The questions the structure raises but cannot answer.

    On a handover with no knowledge transfer these are worth as much as the
    description itself: they are exactly what to ask in the one meeting you get.
    Each one names the evidence, so nobody has to take it on trust.
    """
    questions = []

    for table in sorted(schema["tables"], key=lambda t: t["name"]):
        label = humanise(table["name"])
        rows = (table.get("row_count") or {}).get("value")
        orphan = table["name"] in relations["orphan_tables"]
        wide = len(table["columns"]) > 40

        if rows == 0:
            questions.append({
                "question": f"Is {label} used at all?",
                "why": "The table exists but holds no records, which usually means a feature was "
                       "never switched on, or the data has moved somewhere else.",
            })
        elif orphan and wide:
            questions.append({
                "question": f"Is {label} a leftover import?",
                "why": f"It has {len(table['columns'])} columns, holds only about {rows:,} "
                       "records, and is not connected to anything else in the database.",
            })
        elif orphan:
            questions.append({
                "question": f"What is {label} for, and is it still maintained?",
                "why": "Nothing in the database links to it or from it, so its relationship to "
                       "the rest of the system is not visible from the structure.",
            })

        if table.get("comment") and POLICY_HINTS.search(table["comment"]):
            questions.append({
                "question": f"Is the note on {label} still accurate?",
                "why": f"The database records: “{table['comment'].strip()}” A note "
                       "describes the day it was written, not necessarily today.",
            })

        if not table["primary_key"]:
            questions.append({
                "question": f"How is a single {singular(table['name'])} identified today?",
                "why": "The database defines no key for it, so the application must rely on "
                       "something else. Worth knowing before anyone tries to correct or remove "
                       "one record.",
            })

        for column in table["columns"]:
            if column["name"].lower() not in STATUS_COLUMNS or column["name"].lower() == "type":
                continue
            field = humanise(column["name"])
            why = (f"Nothing in the database restricts which {field} values are allowed, so the "
                   f"full set and their meaning live in the application. Any reporting on "
                   f"{label} depends on knowing which of them are final.")
            if column.get("comment"):
                why = (f"The note on this column records: “{column['comment'].strip()}” "
                       "The database does not enforce that list, so confirm it still holds.")
            questions.append({
                "question": f"What do the {field} values on {a(singular(table['name']))} mean, "
                            "and which count as finished?",
                "why": why,
            })
            break

    for link in relations["relationships"]:
        if link["kind"] != "implied":
            continue
        column = ", ".join(link["from_columns"])
        parent = singular(link["to_table"])
        questions.append({
            "question": f"What is {link['from_table']}.{column} for, and should it always "
                        f"match a real {parent}?",
            "why": "It looks like a reference but has no foreign key behind it, so its purpose "
                   "and whether it is still maintained cannot be established from the structure.",
        })

    for cycle in cycle_statements(schema, relations):
        names = " and ".join(humanise(m) for m in cycle["tables"])
        questions.append({
            "question": f"What is the convention for linking {names}?",
            "why": ("Both links are required, so the order of creation matters and there must be "
                    "a deferred constraint or a fixed sequence."
                    if cycle["all_required"] else
                    "They reference each other through optional fields, so rows can exist with "
                    "the link unset. Whether that is expected, or a gap, is worth confirming."),
        })

    seen, unique = set(), []
    for question in questions:
        if question["question"] not in seen:
            seen.add(question["question"])
            unique.append(question)
    return unique


def derive(schema, relations):
    return {
        "capabilities": capabilities(schema, relations),
        "entities": rules_by_entity(schema, relations),
        "unenforced": unenforced_links(schema, relations),
        "cycles": cycle_statements(schema, relations),
        "questions": client_questions(schema, relations),
    }
