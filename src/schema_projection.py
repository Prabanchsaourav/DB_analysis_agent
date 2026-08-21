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


def _column_token(column, primary_key, fk_columns):
    """`email:varchar(255)!` - name, type, ! when required, and a key marker."""
    token = f"{column['name']}:{_short_type(column['type'])}"
    if not column["nullable"]:
        token += "!"
    if column["name"] in primary_key:
        token += " [pk]"
    elif column["name"] in fk_columns:
        token += " [fk]"
    if column.get("comment"):
        token += f" -- {column['comment']}"
    return token


def _short_type(sql_type):
    """Types only matter here as a rough shape, so drop the precision noise."""
    text = str(sql_type).lower()
    text = re.sub(r"\s+", " ", text).strip()
    text = text.replace("character varying", "varchar")
    text = text.replace("timestamp with time zone", "timestamptz")
    text = text.replace("timestamp without time zone", "timestamp")
    text = text.replace("double precision", "float")
    return text


def project_schema(schema, relations):
    """The compact fact form. Everything the model is allowed to see."""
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
        tables.append({
            "name": table["name"],
            "schema": table["schema"],
            "rows": row_count.get("value"),
            "row_method": row_count.get("method"),
            "comment": table.get("comment"),
            "clarity": _clarity(table),
            "column_count": len(table["columns"]),
            "columns": [
                _column_token(c, table["primary_key"], fk_columns) for c in table["columns"]
            ],
            "primary_key": table["primary_key"],
            "index_count": len(table.get("indexes", [])),
        })

    return {
        "dialect": schema["dialect"],
        "schemas": schema["schemas"],
        "table_count": len(tables),
        "tables": tables,
        "relationships": relationships,
        "views": [v["name"] for v in schema.get("views", [])],
        "signals": {
            "junction_tables": relations["junction_tables"],
            "orphan_tables": relations["orphan_tables"],
            "self_references": relations["self_references"],
            "cycles": relations["cycles"],
            "hubs": [h["table"] for h in relations["hubs"]],
            "unenforced_links": relations["implied_count"],
        },
    }


def render_projection(projection):
    """The projection as the text actually sent. Terse on purpose - every line costs."""
    lines = [
        f"DATABASE: {projection['dialect']}, schemas: {', '.join(str(s) for s in projection['schemas'])}",
        f"TABLES: {projection['table_count']}",
        "",
    ]

    for table in projection["tables"]:
        header = f"## {table['name']}"
        if table["rows"] is not None:
            header += f"  (~{table['rows']:,} rows)"
        if table["clarity"] == "low":
            header += "  [opaque name]"
        lines.append(header)
        if table["comment"]:
            lines.append(f"comment: {table['comment']}")
        lines.extend(f"  {c}" for c in table["columns"])
        lines.append("")

    if projection["relationships"]:
        lines.append("## RELATIONSHIPS  (-> enforced, ~> inferred from naming only)")
        lines.extend(f"  {r}" for r in projection["relationships"])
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
    if projection["views"]:
        lines.append(f"  views: {', '.join(projection['views'])}")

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
