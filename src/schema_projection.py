"""Compresses the extracted facts into the compact form the model reads.

Two jobs, both pure functions with no API calls and no database access:

1.  **Project** - schema.json and relations.json are verbose because they are
    written for tooling. The model only needs names, types, keys, links and
    comments, so we strip the rest and use a terse encoding. That is roughly a
    4x reduction, which is the difference between a large client database
    fitting in one request and not.

2.  **Chunk** - above a threshold we split the schema into groups. The split
    follows the relationship graph, so tables that reference each other stay in
    the same group: a model shown half a subsystem describes it badly. Each
    chunk also carries the names of the tables it links to outside itself, so
    nothing looks orphaned that is not.

Growing databases produce more chunks, never bigger ones, which is what makes
the interpretation stage scale.
"""

import os
import re
from collections import deque

# A table whose name looks like a person chose it deliberately can be described
# with confidence; one called tbl_x_2 cannot. Deterministic, so the report can
# state its own confidence rather than leaving the model to claim it.
OPAQUE_NAME_PATTERNS = (
    r"^(tbl|tb|t)[_\d]",          # tbl_1, t_004
    r"^[a-z]{1,3}\d+$",           # ab12
    r"\d{3,}$",                   # anything ending in a long number
    r"^(temp|tmp|bak|backup|old|copy|new|test)[_\d]",
    r"^z_",                       # the classic "parked" prefix
)

DEFAULT_CHUNK_TABLE_COUNT = 60


def _clarity(table):
    """high when the name (or a comment) explains itself, low when it does not."""
    if table.get("comment"):
        return "high"
    name = table["name"].lower()
    if any(re.search(pattern, name) for pattern in OPAQUE_NAME_PATTERNS):
        return "low"
    words = [w for w in re.split(r"[_\W]+", name) if w]
    if not words or all(len(w) <= 2 for w in words):
        return "low"
    return "high"


def _profile_token(facts):
    """What the data itself says about a column, in as few characters as possible.

    This is the part the model cannot get from structure: `{pending 25%, shipped 24%,
    delivered 25%, cancelled 26%}` is an order lifecycle, and no amount of reading the
    column name gets you there.
    """
    if not facts or not facts.get("profiled"):
        return ""

    distinct = facts.get("distinct")
    rate = facts.get("null_rate")
    withheld = facts.get("values_withheld") or ""

    # Wholly empty: say so once and stop. A dormant import table has dozens of these
    # and repeating the reason on every one buys nothing.
    if rate == 1.0 or (distinct == 0 and not facts.get("values")):
        return "  {empty}"

    parts = []
    if rate:
        filled = (1 - rate) * 100
        parts.append(f"{'<1' if 0 < filled < 1 else round(filled)}% filled")

    if facts.get("values"):
        total = sum(v["count"] for v in facts["values"]) or 1
        shown = ", ".join(
            f"{v['value']} {round(v['count'] * 100 / total)}%" for v in facts["values"]
        )
        more = f" (+{distinct - len(facts['values'])} more)" \
            if distinct and distinct > len(facts["values"]) else ""
        parts.append(f"values: {shown}{more}")
        return f"  {{{'; '.join(parts)}}}"

    if distinct is not None:
        parts.append(f"{distinct} distinct")

    # An identifier's numeric range is an artefact of the sequence, not a business
    # fact, so it is left out. A real measure's range is the scale of the business.
    identifier = withheld == "identifier, not vocabulary"
    if not identifier and facts.get("min") is not None and facts.get("max") is not None:
        span = f"{facts['min']}..{facts['max']}"
        if facts.get("avg") is not None:
            try:
                span += f" avg {round(float(facts['avg']), 2)}"
            except (TypeError, ValueError):
                pass
        parts.append(span)

    # Rows per year is the clearest "is this still running" signal there is: a table
    # whose last entry was three years ago is a part of the business that stopped.
    years = facts.get("rows_per_year") or {}
    if len(years) > 1:
        parts.append("by year: " + ", ".join(f"{y} {n:,}" for y, n in sorted(years.items())))

    # Only worth stating when it is something the model could not otherwise infer -
    # that the data exists but we chose not to look.
    if facts.get("pii_category"):
        parts.append(f"values withheld ({facts['pii_category']})")
    elif withheld.startswith("a sampled value"):
        parts.append("values withheld (look personal)")

    return f"  {{{'; '.join(parts)}}}" if parts else ""


def _column_token(column, primary_key, fk_columns, profile_columns=None):
    """`email:varchar(255)!` - name, type, ! when required, a key marker, then data."""
    token = f"{column['name']}:{_short_type(column['type'])}"
    if not column["nullable"]:
        token += "!"
    if column["name"] in primary_key:
        token += " [pk]"
    elif column["name"] in fk_columns:
        token += " [fk]"
    # A default is a business decision written into the schema - "status defaults to
    # pending" tells you where a lifecycle starts.
    if column.get("default") is not None:
        token += f" ={_short_default(column['default'])}"
    if column.get("comment"):
        token += f" -- {column['comment']}"
    token += _profile_token((profile_columns or {}).get(column["name"]))
    return token


def _short_default(default):
    """Defaults carry the dialect's plumbing; keep the part a reader cares about."""
    text = re.sub(r"\s+", " ", str(default)).strip()
    text = re.sub(r"::[a-z_ ]+(\(\d+\))?", "", text)      # postgres casts
    return text[:40] + "..." if len(text) > 40 else text


def _short_type(sql_type):
    """Types only matter here as a rough shape, so drop the precision noise."""
    text = str(sql_type).lower()
    text = re.sub(r"\s+", " ", text).strip()
    text = text.replace("character varying", "varchar")
    text = text.replace("timestamp with time zone", "timestamptz")
    text = text.replace("timestamp without time zone", "timestamp")
    text = text.replace("double precision", "float")
    return text


DEFINITION_MAX_CHARS = 1200


def _short_definition(definition):
    """A view's SQL is business logic in the open. Keep it, but bound it."""
    if not definition:
        return None
    text = re.sub(r"\s+", " ", definition).strip()
    return text[:DEFINITION_MAX_CHARS] + " ...[truncated]" \
        if len(text) > DEFINITION_MAX_CHARS else text


def _profile_notes(profile):
    """What the profiler could not look at, so the model knows its own blind spots."""
    if not profile:
        return ["No data was profiled - this description rests on structure alone."]

    notes = []
    withheld = profile.get("sensitive_columns_withheld", 0)
    if withheld:
        notes.append(
            f"{withheld} column(s) hold data classified as personal or secret. They were "
            "counted but their values were never read, so nothing can be said about what "
            "they contain."
        )
    if profile.get("values_withheld_by_content"):
        notes.append(
            f"{profile['values_withheld_by_content']} further column(s) had their values "
            "withheld because the values themselves looked personal."
        )
    for entry in profile.get("skipped_tables", [])[:20]:
        notes.append(f"Table {entry['table']} was not profiled: {entry['reason']}")
    return notes


def project_schema(schema, relations, profile=None):
    """The compact fact form. Everything the model is allowed to see."""
    profile_tables = (profile or {}).get("tables", {})
    relationships = []
    for relation in relations["relationships"]:
        arrow = "->" if relation["kind"] == "declared" else "~>"
        relationships.append(
            f"{relation['from_table']}.{','.join(relation['from_columns'])} {arrow} "
            f"{relation['to_table']} ({relation['cardinality']}"
            + ("" if relation["kind"] == "declared" else ", not enforced")
            + ")"
        )

    tables = []
    for table in schema["tables"]:
        fk_columns = {c for fk in table["foreign_keys"] for c in fk["columns"]}
        row_count = table.get("row_count") or {}
        measured = profile_tables.get(table["name"]) or {}
        profile_columns = measured.get("columns") or {}

        tables.append({
            "name": table["name"],
            "schema": table["schema"],
            # A profiled row count is an exact COUNT(*); fall back to the estimate.
            "rows": measured.get("rows", row_count.get("value")),
            "row_method": "exact" if "rows" in measured else row_count.get("method"),
            "comment": table.get("comment"),
            "clarity": _clarity(table),
            "column_count": len(table["columns"]),
            "columns": [
                _column_token(c, table["primary_key"], fk_columns, profile_columns)
                for c in table["columns"]
            ],
            "primary_key": table["primary_key"],
            "index_count": len(table.get("indexes", [])),
            # Constraints the client's own developers wrote. A CHECK is a business
            # rule stated outright, which beats anything inferred from a name.
            "checks": [
                c["sqltext"] for c in table.get("check_constraints", []) if c.get("sqltext")
            ],
            "unique": [
                ",".join(u["columns"]) for u in table.get("unique_constraints", [])
                if u.get("columns")
            ],
            # What the application queries by, which is a strong hint at how the
            # business actually uses the table.
            "indexed": sorted({
                ",".join(i["columns"]) for i in table.get("indexes", []) if i.get("columns")
            }),
            "profiled": bool(measured),
        })

    return {
        "dialect": schema["dialect"],
        "schemas": schema["schemas"],
        "table_count": len(tables),
        "tables": tables,
        "relationships": relationships,
        "views": [
            {
                "name": v["name"],
                "definition": _short_definition(v.get("definition")),
                "references": v.get("references", []),
            }
            for v in schema.get("views", [])
        ],
        "profiled": bool(profile_tables),
        "profile_notes": _profile_notes(profile),
        "signals": {
            "junction_tables": relations["junction_tables"],
            "orphan_tables": relations["orphan_tables"],
            "self_references": relations["self_references"],
            "cycles": relations["cycles"],
            "hubs": [h["table"] for h in relations["hubs"]],
            "unenforced_links": relations["implied_count"],
        },
    }


EMPTY_RUN_MIN = 3


def _collapse_empty(tokens):
    """Fold a run of wholly-empty columns into one line.

    A parked import table can carry sixty unused columns. Listing each one says the
    same thing sixty times; saying it once, with the names, says it better and leaves
    the budget for the tables that matter.
    """
    output, run = [], []

    def flush():
        if len(run) < EMPTY_RUN_MIN:
            output.extend(run)
        else:
            names = [t.split(":", 1)[0] for t in run]
            output.append(f"{names[0]} ... {names[-1]} ({len(run)} columns, all empty)")
        run.clear()

    for token in tokens:
        if token.endswith("{empty}"):
            run.append(token)
            continue
        flush()
        output.append(token)
    flush()
    return output


def render_projection(projection):
    """The projection as the text actually sent. Terse on purpose - every line costs."""
    lines = [
        f"DATABASE: {projection['dialect']}, schemas: {', '.join(str(s) for s in projection['schemas'])}",
        f"TABLES: {projection['table_count']}",
        "",
    ]

    if projection.get("profiled"):
        lines += [
            "Each column shows what the data itself contains, in braces: how much of it",
            "is populated, and either the values it holds with their share of rows, or a",
            "range, or why the values were not read. Percentages are of non-null rows.",
            "",
        ]

    for table in projection["tables"]:
        header = f"## {table['name']}"
        if table["rows"] is not None:
            exact = table.get("row_method") == "exact"
            header += f"  ({'' if exact else '~'}{table['rows']:,} rows)"
        if table["clarity"] == "low":
            header += "  [opaque name]"
        lines.append(header)
        if table["comment"]:
            lines.append(f"comment: {table['comment']}")
        lines.extend(f"  {c}" for c in _collapse_empty(table["columns"]))
        for check in table.get("checks", []):
            lines.append(f"  RULE: {check}")
        for unique in table.get("unique", []):
            lines.append(f"  UNIQUE: {unique}")
        if table.get("indexed"):
            lines.append(f"  queried by: {'; '.join(table['indexed'])}")
        lines.append("")

    if projection["relationships"]:
        lines.append("## RELATIONSHIPS  (-> enforced, ~> inferred from naming only)")
        lines.extend(f"  {r}" for r in projection["relationships"])
        lines.append("")

    views = projection.get("views") or []
    if views:
        lines.append("## VIEWS  (the client's own saved queries - their logic, in their words)")
        for view in views:
            lines.append(f"### {view['name']}")
            if view.get("references"):
                lines.append(f"  reads: {', '.join(view['references'])}")
            if view.get("definition"):
                lines.append(f"  {view['definition']}")
        lines.append("")

    signals = projection["signals"]
    lines.append("## STRUCTURAL SIGNALS")
    for label, key in [
        ("many-to-many join tables", "junction_tables"),
        ("tables with no relationships", "orphan_tables"),
        ("self-referencing tables", "self_references"),
        ("most connected tables", "hubs"),
    ]:
        if signals[key]:
            lines.append(f"  {label}: {', '.join(signals[key])}")
    if signals["cycles"]:
        lines.append("  reference cycles: " + "; ".join(" -> ".join(c) for c in signals["cycles"]))

    notes = projection.get("profile_notes") or []
    if notes:
        lines.append("")
        lines.append("## WHAT WAS NOT LOOKED AT")
        lines.extend(f"  {n}" for n in notes)

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

def _adjacency(projection, relations):
    """Undirected neighbours, so a subsystem holds together however the FKs point."""
    graph = {t["name"]: set() for t in projection["tables"]}
    for relation in relations["relationships"]:
        source, target = relation["from_table"], relation["to_table"]
        if source in graph and target in graph and source != target:
            graph[source].add(target)
            graph[target].add(source)
    return graph


def _components(graph):
    """Connected groups, largest first - each is a candidate subsystem."""
    seen = set()
    components = []
    for start in sorted(graph):
        if start in seen:
            continue
        queue, group = deque([start]), []
        seen.add(start)
        while queue:
            node = queue.popleft()
            group.append(node)
            for neighbour in sorted(graph[node]):
                if neighbour not in seen:
                    seen.add(neighbour)
                    queue.append(neighbour)
        components.append(sorted(group))
    return sorted(components, key=len, reverse=True)


def _split_oversized(component, graph, limit):
    """Break a component larger than the limit, keeping neighbours adjacent.

    Breadth-first from the most connected table, so each slice is a locally
    connected region rather than an arbitrary cut.
    """
    remaining = set(component)
    slices = []
    while remaining:
        start = max(remaining, key=lambda n: (len(graph[n] & remaining), n))
        queue, current, seen = deque([start]), [], {start}
        while queue and len(current) < limit:
            node = queue.popleft()
            current.append(node)
            for neighbour in sorted(graph[node] & remaining):
                if neighbour not in seen:
                    seen.add(neighbour)
                    queue.append(neighbour)
        remaining -= set(current)
        slices.append(sorted(current))
    return slices


def chunk_tables(projection, relations, max_tables=None):
    """Table names grouped into chunks that each fit in one request."""
    limit = max_tables or int(os.getenv("LLM_CHUNK_TABLE_COUNT", DEFAULT_CHUNK_TABLE_COUNT))
    if projection["table_count"] <= limit:
        return [[t["name"] for t in projection["tables"]]]

    graph = _adjacency(projection, relations)

    groups = []
    for component in _components(graph):
        if len(component) > limit:
            groups.extend(_split_oversized(component, graph, limit))
        else:
            groups.append(component)

    # Pack the small groups together so we do not spend a request on two tables.
    chunks, current = [], []
    for group in groups:
        if current and len(current) + len(group) > limit:
            chunks.append(current)
            current = []
        current.extend(group)
    if current:
        chunks.append(current)

    return chunks


def subset(projection, table_names):
    """A projection narrowed to some tables, keeping the links that leave it."""
    wanted = set(table_names)
    tables = [t for t in projection["tables"] if t["name"] in wanted]

    inside, crossing = [], []
    for line in projection["relationships"]:
        source = line.split(".", 1)[0]
        target = line.split(" ")[2] if len(line.split(" ")) > 2 else ""
        if source in wanted and target in wanted:
            inside.append(line)
        elif source in wanted or target in wanted:
            crossing.append(line)

    signals = {
        key: ([v for v in value if v in wanted] if isinstance(value, list) and value
              and isinstance(value[0], str) else value)
        for key, value in projection["signals"].items()
    }
    signals["cycles"] = [c for c in projection["signals"]["cycles"] if set(c) & wanted]

    return {
        **projection,
        "table_count": len(tables),
        "tables": tables,
        "relationships": inside,
        "external_relationships": crossing,
        "signals": signals,
    }


def projection_summary(projection):
    """Rough size, for logging and the token preflight."""
    text = render_projection(projection)
    return {
        "tables": projection["table_count"],
        "characters": len(text),
        "approx_tokens": len(text) // 4,
    }
