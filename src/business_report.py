"""Builds the business-facing report: one self-contained HTML page.

The Markdown report is for engineers. This one is for the people who have to
decide something about a system nobody can explain to them - what it does, how
big it is, what is risky about it, and what to ask the client.

Two rules shape the whole file:

* **Self-contained.** Styles are inlined and the diagram is SVG we draw
  ourselves. No fonts, scripts or images are fetched, so the page renders in a
  browser with no internet and survives being emailed as a single file.
* **Facts and interpretation are visibly different.** Anything the model
  inferred is marked as such and carries a confidence level. A reader must never
  have to guess which parts the database stated and which parts we deduced.

The page still renders when the interpretation stage did not run - it falls back
to the factual sections with a banner explaining what is missing.
"""

import html
import json
import logging
import math
import os
from datetime import datetime
from pathlib import Path

from audit import log_audit
from business_rules import derive

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logger = logging.getLogger("business-report")

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "./output"))
SCHEMA_FILE = OUTPUT_DIR / "schema.json"
RELATIONS_FILE = OUTPUT_DIR / "relations.json"
NARRATIVE_FILE = OUTPUT_DIR / "narrative.json"
BUSINESS_REPORT_FILE = OUTPUT_DIR / "business_report.html"

CONFIDENCE_LABEL = {
    "high": ("Clear", "conf-high"),
    "medium": ("Probable", "conf-medium"),
    "low": ("Uncertain", "conf-low"),
}

SEVERITY_LABEL = {
    "high": ("High", "sev-high"),
    "medium": ("Medium", "sev-medium"),
    "low": ("Low", "sev-low"),
}

STYLES = """
:root {
  --ink: #14181f; --muted: #5b6572; --line: #e3e7ec; --bg: #ffffff;
  --panel: #f7f9fb; --accent: #1f6feb; --accent-soft: #eaf1fd;
  --high: #b42318; --medium: #b54708; --low: #667085;
  --high-bg: #fef3f2; --medium-bg: #fffaeb; --low-bg: #f4f5f7;
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--ink);
  font: 16px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
}
.page { max-width: 960px; margin: 0 auto; padding: 48px 32px 96px; }
h1 { font-size: 30px; line-height: 1.25; margin: 0 0 8px; letter-spacing: -0.02em; }
h2 {
  font-size: 21px; margin: 48px 0 14px; padding-top: 22px;
  border-top: 1px solid var(--line); letter-spacing: -0.01em;
}
h3 { font-size: 16px; margin: 26px 0 6px; }
p { margin: 0 0 14px; }
.lede { color: var(--muted); font-size: 15px; margin-bottom: 28px; }
.note {
  background: var(--panel); border-left: 3px solid var(--accent);
  padding: 14px 18px; border-radius: 0 8px 8px 0; font-size: 14px;
  color: var(--muted); margin: 0 0 24px;
}
.note strong { color: var(--ink); }
.warn { border-left-color: var(--medium); background: var(--medium-bg); }
.tag {
  display: inline-block; font-size: 11px; font-weight: 700; letter-spacing: .06em;
  text-transform: uppercase; padding: 2px 7px; border-radius: 4px; vertical-align: 2px;
}
.tag-interpreted { background: var(--accent-soft); color: var(--accent); }
.tag-fact { background: #eaf6ee; color: #1a7f43; }
.conf-high { background: #eaf6ee; color: #1a7f43; }
.conf-medium { background: var(--medium-bg); color: var(--medium); }
.conf-low { background: var(--low-bg); color: var(--low); }
.sev-high { background: var(--high-bg); color: var(--high); }
.sev-medium { background: var(--medium-bg); color: var(--medium); }
.sev-low { background: var(--low-bg); color: var(--low); }
.stats { display: flex; flex-wrap: wrap; gap: 12px; margin: 0 0 8px; }
.stat {
  flex: 1 1 150px; background: var(--panel); border: 1px solid var(--line);
  border-radius: 10px; padding: 14px 16px;
}
.stat .n { font-size: 26px; font-weight: 700; letter-spacing: -0.02em; }
.stat .l { font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: .05em; }
.domain {
  border: 1px solid var(--line); border-radius: 10px; padding: 18px 20px; margin-bottom: 14px;
}
.domain h3 { margin: 0 0 4px; display: flex; align-items: center; gap: 10px; }
.domain .meta { font-size: 13px; color: var(--muted); margin-bottom: 10px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px;
  background: var(--panel); border: 1px solid var(--line); border-radius: 5px; padding: 2px 7px;
}
table { width: 100%; border-collapse: collapse; font-size: 14px; margin-bottom: 8px; }
th {
  text-align: left; font-size: 11px; text-transform: uppercase; letter-spacing: .05em;
  color: var(--muted); border-bottom: 1px solid var(--line); padding: 8px 10px;
}
td { border-bottom: 1px solid var(--line); padding: 9px 10px; vertical-align: top; }
td.name { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 13px; white-space: nowrap; }
td.num { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.bar { height: 7px; background: var(--accent); border-radius: 4px; min-width: 2px; }
.risk {
  border: 1px solid var(--line); border-left-width: 4px; border-radius: 8px;
  padding: 16px 18px; margin-bottom: 12px;
}
.risk.high { border-left-color: var(--high); }
.risk.medium { border-left-color: var(--medium); }
.risk.low { border-left-color: var(--low); }
.risk h3 { margin: 0 0 6px; }
.risk .evidence { font-size: 13px; color: var(--muted); margin: 8px 0 0; }
ol.questions { padding-left: 20px; }
ol.questions li { margin-bottom: 14px; }
ol.questions .why { display: block; font-size: 13px; color: var(--muted); }
ul.plain { padding-left: 20px; }
ul.plain li { margin-bottom: 8px; }
blockquote.doc {
  margin: 0 0 12px; padding: 10px 16px; border-left: 3px solid #1a7f43;
  background: #f2f9f4; border-radius: 0 8px 8px 0; font-size: 14px;
}
blockquote.doc .src { display: block; margin-top: 4px; font-size: 12px; color: var(--muted); }
.map { border: 1px solid var(--line); border-radius: 10px; padding: 12px; overflow-x: auto; }
footer {
  margin-top: 56px; padding-top: 20px; border-top: 1px solid var(--line);
  font-size: 13px; color: var(--muted);
}
@media print {
  .page { padding: 0; max-width: none; }
  h2 { break-after: avoid; }
  .risk, .domain { break-inside: avoid; }
}
"""


def esc(value):
    return html.escape(str(value if value is not None else ""))


def _rows(table):
    count = (table.get("row_count") or {}).get("value")
    return count if isinstance(count, int) else None


def _is_stale(table):
    return bool((table.get("row_count") or {}).get("stale"))


def _fmt_rows(count):
    return "unknown" if count is None else f"~{count:,}"


def _row_text(table):
    """The count as it should be read, including how much to trust it."""
    row_count = table.get("row_count") or {}
    value = row_count.get("value")
    if value is None:
        return "unknown"
    if row_count.get("method") == "exact":
        return f"{value:,}"
    return f"~{value:,}*" if row_count.get("stale") else f"~{value:,}"


def _badge(mapping, key):
    label, css = mapping.get(key, (key.title(), "conf-low"))
    return f'<span class="tag {css}">{esc(label)}</span>'


# ---------------------------------------------------------------------------
# The domain map - drawn here so the page needs nothing from the internet
# ---------------------------------------------------------------------------

def _domain_map_svg(domains, relations, unassigned_count):
    """Business areas as boxes, with a line wherever data crosses between them.

    Laid out on a grid rather than a circle: a grid cannot overlap however many
    areas there are, and the canvas grows by rows instead of leaving dead space.
    """
    nodes = [{"name": d["name"], "size": len(d["tables"]), "tables": set(d["tables"])}
             for d in domains]
    if unassigned_count:
        nodes.append({"name": "Not yet described", "size": unassigned_count, "tables": set()})
    if not nodes:
        return ""

    box_w, box_h = 196, 64
    gap_x, gap_y = 46, 60
    pad = 26

    columns = min(4, max(1, math.ceil(math.sqrt(len(nodes)))))
    rows = math.ceil(len(nodes) / columns)
    width = pad * 2 + columns * box_w + (columns - 1) * gap_x
    height = pad * 2 + rows * box_h + (rows - 1) * gap_y

    positions = {}
    for index, node in enumerate(nodes):
        row, column = divmod(index, columns)
        # Centre the last row when it is not full, so the map stays balanced.
        in_row = min(columns, len(nodes) - row * columns)
        row_width = in_row * box_w + (in_row - 1) * gap_x
        left = (width - row_width) / 2 + column * (box_w + gap_x)
        top = pad + row * (box_h + gap_y)
        positions[node["name"]] = (left + box_w / 2, top + box_h / 2)

    owner = {}
    for node in nodes:
        for table in node["tables"]:
            owner[table] = node["name"]

    crossings = {}
    for relation in relations["relationships"]:
        source = owner.get(relation["from_table"])
        target = owner.get(relation["to_table"])
        if source and target and source != target:
            key = tuple(sorted((source, target)))
            crossings[key] = crossings.get(key, 0) + 1

    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" role="img" '
        'aria-label="Map of business areas and the links between them" '
        'xmlns="http://www.w3.org/2000/svg" font-family="-apple-system, Segoe UI, Roboto, sans-serif">'
    ]

    # Links first, so the boxes sit on top of them.
    for (a, b), count in sorted(crossings.items()):
        (x1, y1), (x2, y2) = positions[a], positions[b]
        parts.append(
            f'<line x1="{x1:.0f}" y1="{y1:.0f}" x2="{x2:.0f}" y2="{y2:.0f}" '
            f'stroke="#c3ccd8" stroke-width="{min(1.5 + count, 6)}" stroke-linecap="round" />'
        )
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        # White halo behind the number so it stays readable over a line.
        parts.append(
            f'<text x="{mx:.0f}" y="{my:.0f}" text-anchor="middle" dominant-baseline="middle" '
            f'font-size="11" fill="#5b6572" stroke="#ffffff" stroke-width="4" '
            f'paint-order="stroke">{count}</text>'
        )

    for node in nodes:
        x, y = positions[node["name"]]
        left, top = x - box_w / 2, y - box_h / 2
        placeholder = node["name"] == "Not yet described"
        fill = "#f4f5f7" if placeholder else "#eaf1fd"
        stroke = "#c3ccd8" if placeholder else "#1f6feb"
        parts.append(
            f'<rect x="{left:.0f}" y="{top:.0f}" width="{box_w}" height="{box_h}" rx="10" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.5" />'
        )
        name = node["name"] if len(node["name"]) <= 26 else node["name"][:24] + "\u2026"
        parts.append(
            f'<text x="{x:.0f}" y="{y - 5:.0f}" text-anchor="middle" font-size="13" '
            f'font-weight="600" fill="#14181f">{esc(name)}</text>'
        )
        label = "1 table" if node["size"] == 1 else f'{node["size"]} tables'
        parts.append(
            f'<text x="{x:.0f}" y="{y + 14:.0f}" text-anchor="middle" font-size="11" '
            f'fill="#5b6572">{label}</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------

def _header(w, schema, relations, narrative, system_name):
    generated = datetime.now().strftime("%d %B %Y")
    w(f"<h1>{esc(system_name)}</h1>")
    w('<p class="lede">Database review for handover · '
      f'{esc(schema["dialect"])} · {len(schema["tables"])} tables · {esc(generated)}</p>')

    w('<div class="note"><strong>How this was produced.</strong> The database was inspected '
      'using a read-only connection. Only its structure was read — table and column names, '
      'types, keys, relationships and approximate sizes. '
      '<strong>No business records were read at any point.</strong> '
      'Everything below is derived from that structure alone.')
    if narrative:
        w(' Sections marked <span class="tag tag-interpreted">Interpreted</span> are conclusions '
          'drawn from the structure, not statements the database made. Each carries a confidence '
          'level.')
    w("</div>")

    if not narrative:
        w('<div class="note warn"><strong>Interpretation unavailable.</strong> The rules and '
          'capabilities below are read directly from the database and are complete. What is '
          'missing is the interpretation on top of them: what this system is for, the tables '
          'grouped into named business areas, and the questions worth putting to the client.'
          '</div>')


def _at_a_glance(w, schema, relations):
    total_rows = sum(r for r in (_rows(t) for t in schema["tables"]) if r)
    w("<h2>At a glance</h2>")
    w('<div class="stats">')
    for value, label in [
        (f'{len(schema["tables"])}', "Tables"),
        (f"~{total_rows:,}", "Records (approx.)"),
        (f'{relations["declared_count"]}', "Enforced links"),
        (f'{relations["implied_count"]}', "Unenforced links"),
        (f'{len(relations["orphan_tables"])}', "Standalone tables"),
    ]:
        w(f'<div class="stat"><div class="n">{esc(value)}</div><div class="l">{esc(label)}</div></div>')
    w("</div>")


def _documented(w, schema):
    """Comments the original developers left, quoted verbatim.

    On a handover this is the only first-hand explanation that exists anywhere,
    so it goes near the top and outranks anything we inferred.
    """
    tables = [t for t in schema["tables"] if t.get("comment")]
    columns = [
        (t["name"], c["name"], c["comment"])
        for t in schema["tables"] for c in t["columns"] if c.get("comment")
    ]
    views = [v for v in schema.get("views", []) if v.get("comment")]
    if not tables and not columns and not views:
        return

    w('<h2>What the original developers documented '
      '<span class="tag tag-fact">Stated by the database</span></h2>')
    w("<p>Notes left inside the database itself. These are first-hand and were not inferred by "
      "this review, so where they disagree with anything below, believe these.</p>")

    for table in sorted(tables + views, key=lambda t: t["name"]):
        w(f'<blockquote class="doc">{esc(table["comment"])}'
          f'<span class="src">on <code>{esc(table["name"])}</code></span></blockquote>')
    for table_name, column_name, comment in sorted(columns):
        w(f'<blockquote class="doc">{esc(comment)}'
          f'<span class="src">on <code>{esc(table_name)}.{esc(column_name)}</code></span>'
          "</blockquote>")


def _relationship_shape(w, schema, relations, derived):
    """The shape of the graph, with each kind named rather than implied."""
    counts = {"1-1": 0, "1-N": 0, "M-N": 0}
    for relation in relations["relationships"]:
        if relation["kind"] == "declared" and relation["cardinality"] in counts:
            counts[relation["cardinality"]] += 1

    cross_schema = [
        (f"{t['schema']}.{t['name']}", f"{fk['referred_schema']}.{fk['referred_table']}")
        for t in schema["tables"] for fk in t["foreign_keys"]
        if fk.get("referred_schema") and fk["referred_schema"] != t["schema"]
    ]

    w('<h2>How the data connects <span class="tag tag-fact">Measured</span></h2>')
    w('<ul class="plain">')
    if counts["1-N"]:
        w(f"<li><b>{counts['1-N']} one-to-many</b> links — the ordinary case, where one record "
          "owns several others.</li>")
    if counts["1-1"]:
        w(f"<li><b>{counts['1-1']} one-to-one</b> link(s) — a record that may have exactly one "
          "counterpart, no more.</li>")
    if counts["M-N"]:
        pairs = ", ".join(relations["junction_tables"])
        w(f"<li><b>Many-to-many</b>, handled through {esc(pairs)} — records on both sides can be "
          "linked to any number on the other.</li>")
    if relations["self_references"]:
        w(f"<li><b>Self-referencing:</b> {esc(', '.join(relations['self_references']))} — records "
          "of the same kind nest inside each other.</li>")
    for cycle in derived["cycles"]:
        w(f"<li><b>Circular:</b> {esc(cycle['text'])}</li>")
    if cross_schema:
        pairs = "; ".join(f"{child} → {parent}" for child, parent in cross_schema)
        dependents = sorted({child.split(".")[0] for child, _ in cross_schema})
        providers = sorted({parent.split(".")[0] for _, parent in cross_schema})
        w(f"<li><b>Across schemas:</b> {esc(pairs)}. The "
          f"<code>{esc(', '.join(dependents))}</code> part of the database is therefore not "
          f"self-contained — it depends on records held in "
          f"<code>{esc(', '.join(providers))}</code>, so the two cannot be moved, restored or "
          "handed over separately.</li>")
    if relations["orphan_tables"]:
        w(f"<li><b>Standing alone:</b> {esc(', '.join(relations['orphan_tables']))} — connected "
          "to nothing else here.</li>")
    w("</ul>")


def _views(w, schema):
    """Saved views, described by what their definition actually does."""
    views = schema.get("views", [])
    if not views:
        return
    w('<h2>Saved views <span class="tag tag-fact">Measured</span></h2>')
    w("<p>A view is a stored query kept under a name. Each one below is described by what its "
      "definition draws on — how often anyone uses it is not something the database records.</p>")
    w('<ul class="plain">')
    for view in sorted(views, key=lambda v: v["name"]):
        parts = [f"<code>{esc(view['name'])}</code> ({len(view['columns'])} columns)"]
        if view.get("references"):
            parts.append("draws on " + ", ".join(f"<code>{esc(r)}</code>"
                                                 for r in view["references"]))
        if view.get("filters"):
            parts.append("and excludes some rows")
        if view.get("aggregates"):
            parts.append("and summarises rather than listing them")
        w("<li>" + ", ".join(parts) + ".")
        if view.get("comment"):
            w(f'<blockquote class="doc">{esc(view["comment"])}'
              '<span class="src">the developers\' own note</span></blockquote>')
        w("</li>")
    w("</ul>")


def _summary(w, narrative):
    w('<h2>What this system appears to be <span class="tag tag-interpreted">Interpreted</span></h2>')
    for paragraph in [p.strip() for p in narrative["system_summary"].split("\n") if p.strip()]:
        w(f"<p>{esc(paragraph)}</p>")


def _domains(w, narrative, schema, relations):
    domains = narrative["domains"]
    described = {t for d in domains for t in d["tables"]}
    unassigned = [t["name"] for t in schema["tables"] if t["name"] not in described]

    w('<h2>Business areas <span class="tag tag-interpreted">Interpreted</span></h2>')
    w(f"<p>The {len(schema['tables'])} tables group into {len(domains)} areas of the business.</p>")

    svg = _domain_map_svg(domains, relations, len(unassigned))
    if svg:
        w(f'<div class="map">{svg}</div>')
        w('<p class="lede">Each box is a business area; a line means data flows between them, '
          'and the number is how many connections there are.</p>')

    rows_by_table = {t["name"]: _rows(t) for t in schema["tables"]}
    for domain in domains:
        rows = sum(r for r in (rows_by_table.get(t) for t in domain["tables"]) if r)
        w('<div class="domain">')
        w(f'<h3>{esc(domain["name"])} {_badge(CONFIDENCE_LABEL, domain["confidence"])}</h3>')
        w(f'<div class="meta">{len(domain["tables"])} tables · ~{rows:,} records</div>')
        w(f"<p>{esc(domain['description'])}</p>")
        w('<div class="chips">'
          + "".join(f'<span class="chip">{esc(t)}</span>' for t in domain["tables"])
          + "</div>")
        w("</div>")

    if unassigned:
        w('<div class="domain">')
        w('<h3>Not yet described <span class="tag conf-low">Uncertain</span></h3>')
        w(f'<div class="meta">{len(unassigned)} tables</div>')
        w("<p>These tables could not be placed in a business area from their structure alone. "
          "They are strong candidates for the client conversation.</p>")
        w('<div class="chips">'
          + "".join(f'<span class="chip">{esc(t)}</span>' for t in unassigned)
          + "</div>")
        w("</div>")


def _capabilities(w, derived):
    """What the system supports - read off the relationships, not interpreted."""
    statements = derived["capabilities"]
    if not statements:
        return
    w('<h2>What the system supports <span class="tag tag-fact">Measured</span></h2>')
    w("<p>Each line is a rule the database itself is built around, so it holds regardless of "
      "what the application does.</p>")
    w('<ul class="plain">')
    for statement in statements:
        w(f"<li>{esc(statement['text'])}</li>")
    w("</ul>")

    unenforced = derived["unenforced"]
    if unenforced:
        w('<div class="note warn"><strong>Assumed, but not enforced.</strong><ul class="plain">'
          + "".join(f"<li>{esc(u['text'])}</li>" for u in unenforced)
          + "</ul></div>")


def _rules(w, derived, schema):
    """Per entity, the rules nobody can break through the database."""
    entities = derived["entities"]
    if not entities:
        return
    by_name = {t["name"]: t for t in schema["tables"]}
    w('<h2>The rules it enforces <span class="tag tag-fact">Measured</span></h2>')
    w("<p>What the system will and will not accept, entity by entity. These are the constraints "
      "any replacement or migration has to honour.</p>")
    for entity in entities:
        rows = "" if entity["rows"] is None else f' · ~{entity["rows"]:,} records'
        w('<div class="domain">')
        w(f'<h3>{esc(entity["label"])}</h3>')
        w(f'<div class="meta"><span class="chip">{esc(entity["table"])}</span>{esc(rows)}</div>')

        table = by_name.get(entity["table"], {})
        if table.get("comment"):
            w(f'<blockquote class="doc">{esc(table["comment"])}'
              '<span class="src">the developers\' own note</span></blockquote>')

        w('<ul class="plain">' + "".join(f"<li>{esc(r)}</li>" for r in entity["rules"]) + "</ul>")

        documented = [(c["name"], c["comment"]) for c in table.get("columns", [])
                      if c.get("comment")]
        for column_name, comment in documented:
            w(f'<blockquote class="doc">{esc(comment)}'
              f'<span class="src">on <code>{esc(column_name)}</code></span></blockquote>')
        w("</div>")


def _inventory(w, schema, relations):
    """The table listing, kept as an appendix rather than as the report."""
    referenced_by = {}
    for relation in relations["relationships"]:
        if relation["kind"] == "declared" and relation["from_table"] != relation["to_table"]:
            referenced_by.setdefault(relation["to_table"], set()).add(relation["from_table"])

    w("<h2>Appendix: table inventory</h2>")
    w("<table><thead><tr><th>Table</th><th style='text-align:right'>Columns</th>"
      "<th style='text-align:right'>Records</th><th>Depends on</th>"
      "<th>Referenced by</th></tr></thead><tbody>")
    for table in sorted(schema["tables"], key=lambda t: t["name"]):
        depends = sorted({fk["referred_table"] for fk in table["foreign_keys"]}
                         - {table["name"]})
        used_by = sorted(referenced_by.get(table["name"], set()))
        w(f'<tr><td class="name">{esc(table["name"])}</td>'
          f'<td class="num">{len(table["columns"])}</td>'
          f'<td class="num">{esc(_row_text(table))}</td>'
          f'<td>{esc(", ".join(depends) or "—")}</td>'
          f'<td>{esc(", ".join(used_by) or "—")}</td></tr>')
    w("</tbody></table>")


def _glossary(w, schema, narrative):
    glossary = narrative["glossary"] if narrative else {}
    area_of = {}
    if narrative:
        for domain in narrative["domains"]:
            for table in domain["tables"]:
                area_of[table] = domain["name"]

    if not narrative:
        return          # without interpretation there is nothing to say here

    w("<h2>What each table holds</h2>")
    w('<p>One line per table. <span class="tag tag-interpreted">Interpreted</span> — the '
      'purpose is inferred from names and relationships; the size is measured.</p>')
    w("<table><thead><tr><th>Table</th><th>Business area</th><th>Appears to hold</th>"
      "<th style='text-align:right'>Records</th><th>Confidence</th></tr></thead><tbody>")

    for table in sorted(schema["tables"], key=lambda t: t["name"]):
        entry = glossary.get(table["name"])
        # A comment written by whoever built the table beats anything inferred.
        if table.get("comment"):
            purpose, confidence = table["comment"], "high"
        else:
            purpose = entry["purpose"] if entry else "Not described."
            confidence = entry["confidence"] if entry else "low"
        w(f'<tr><td class="name">{esc(table["name"])}</td>'
          f'<td>{esc(area_of.get(table["name"], "—"))}</td>'
          f"<td>{esc(purpose)}</td>"
          f'<td class="num">{esc(_row_text(table))}</td>'
          f"<td>{_badge(CONFIDENCE_LABEL, confidence)}</td></tr>")
    w("</tbody></table>")


def _scale(w, schema):
    sized = [(t["name"], _rows(t)) for t in schema["tables"] if _rows(t)]
    empty = [t["name"] for t in schema["tables"] if _rows(t) == 0]
    if not sized and not empty:
        return

    w('<h2>Where the volume is <span class="tag tag-fact">Measured</span></h2>')
    w("<p>Record counts are the database's own estimates, accurate enough to compare tables "
      "against each other but not exact. Nothing here required reading a single record.</p>")

    if sized:
        sized.sort(key=lambda pair: pair[1], reverse=True)
        largest = sized[0][1]
        by_name = {t["name"]: t for t in schema["tables"]}
        w("<table><thead><tr><th>Table</th><th style='text-align:right'>Records</th>"
          "<th style='width:45%'></th></tr></thead><tbody>")
        for name, count in sized[:15]:
            width = max(1, round(100 * count / largest))
            w(f'<tr><td class="name">{esc(name)}</td>'
              f'<td class="num">{esc(_row_text(by_name[name]))}</td>'
              f'<td><div class="bar" style="width:{width}%"></div></td></tr>')
        w("</tbody></table>")
        if any(_is_stale(by_name[name]) for name, _ in sized):
            w("<p class=\"lede\">* The database has not refreshed its estimate for this table "
              "recently, so treat the number as indicative only.</p>")

    if empty:
        w(f"<p><strong>Estimated empty:</strong> {esc(', '.join(sorted(empty)))}. "
          "An empty table often means an abandoned feature or one that was never switched on — "
          "worth confirming with the client.</p>")


def _risks(w, narrative):
    risks = narrative["risks"]
    w('<h2>Risks <span class="tag tag-interpreted">Interpreted</span></h2>')
    if not risks:
        w("<p>No significant risks were identified from the structure.</p>")
        return
    order = {"high": 0, "medium": 1, "low": 2}
    for risk in sorted(risks, key=lambda r: order.get(r["severity"], 3)):
        w(f'<div class="risk {esc(risk["severity"])}">')
        w(f'<h3>{esc(risk["title"])} {_badge(SEVERITY_LABEL, risk["severity"])}</h3>')
        w(f"<p>{esc(risk['business_impact'])}</p>")
        w(f'<p class="evidence"><strong>Based on:</strong> {esc(risk["evidence"])}'
          + (f' · Affects: {esc(", ".join(risk["tables"]))}' if risk["tables"] else "")
          + "</p>")
        w("</div>")


def _limits(w, narrative, schema):
    w("<h2>What we could not determine</h2>")
    w("<p>This review read the database's structure, not its contents. The following could not "
      "be established and would need either the client's input or a separate exercise:</p>")
    w('<ul class="plain">')
    w("<li>Whether the data in each table is actually accurate, complete or current — only that "
      "the tables exist and roughly how many records they hold.</li>")
    w("<li>What any unclearly-named column really contains.</li>")
    w("<li>Which parts of the system are actively used today, as opposed to simply present.</li>")
    w("<li>Anything held outside this database — files, other systems, or logic living in the "
      "application code.</li>")
    stale = [t["name"] for t in schema["tables"] if _is_stale(t)]
    unknown = [t["name"] for t in schema["tables"] if _rows(t) is None]
    if stale:
        w(f"<li>The record counts for {esc(', '.join(sorted(stale)))} come from statistics the "
          "database has not refreshed recently, so they may be out of date.</li>")
    if unknown:
        w(f"<li>No record count could be established for {esc(', '.join(sorted(unknown)))} — the "
          "database has no current statistics for them, and this review does not count rows "
          "itself.</li>")
    for note in schema.get("access_notes", []):
        w(f"<li>{esc(note)}</li>")
    if narrative:
        for unknown in narrative["unknowns"]:
            w(f"<li>{esc(unknown)}</li>")
        verification = narrative.get("verification", {})
        if verification.get("tables_not_described"):
            names = ", ".join(verification["tables_not_described"])
            w(f"<li>The purpose of these tables could not be inferred at all: {esc(names)}.</li>")
        if verification.get("invented_references"):
            w("<li><strong>Note on accuracy:</strong> the automated check removed "
              f"{len(verification['invented_references'])} reference(s) to items that do not exist "
              "in this database before this report was produced.</li>")
    w("</ul>")


def _questions(w, questions, interpreted):
    if not questions:
        return
    tag = ' <span class="tag tag-interpreted">Interpreted</span>' if interpreted else \
          ' <span class="tag tag-fact">Measured</span>'
    w(f"<h2>Questions for the client{tag}</h2>")
    w("<p>The fastest way to close the gaps above. Each is something the structure cannot answer "
      "but someone at the client almost certainly can.</p>")
    w('<ol class="questions">')
    for question in questions:
        w(f"<li>{esc(question['question'])}<span class='why'>{esc(question['why'])}</span></li>")
    w("</ol>")


def _footer(w, schema, narrative):
    w("<footer>")
    w(f"<p>Generated {esc(datetime.now().strftime('%d %B %Y at %H:%M'))} from a read-only "
      f"inspection of the {esc(schema['dialect'])} database. Structure captured "
      f"{esc(schema['extracted_at'][:19].replace('T', ' '))}.</p>")
    if narrative:
        usage = narrative.get("usage", {})
        w(f"<p>Plain-English interpretation produced by {esc(narrative['model'])} from the "
          "structure only, then checked automatically against the real schema. "
          f"Described {narrative.get('verification', {}).get('tables_described', 0)} of "
          f"{narrative.get('verification', {}).get('tables_total', len(schema['tables']))} tables. "
          f"Cost ${usage.get('estimated_cost_usd', 0):.2f}.</p>")
        w("<p>Interpreted sections are inferences and should be confirmed with the client before "
          "being relied upon.</p>")
    w("</footer>")


def build_business_report(schema=None, relations=None, narrative=None, system_name=None):
    schema = schema or json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    relations = relations or json.loads(RELATIONS_FILE.read_text(encoding="utf-8"))
    if narrative is None and NARRATIVE_FILE.exists():
        narrative = json.loads(NARRATIVE_FILE.read_text(encoding="utf-8"))

    system_name = system_name or os.getenv("SYSTEM_NAME", "Database Review")

    out = []
    w = out.append

    w("<!DOCTYPE html>")
    w('<html lang="en"><head><meta charset="utf-8">')
    w('<meta name="viewport" content="width=device-width, initial-scale=1">')
    title = system_name if system_name.lower() == "database review" else f"{system_name} — Database Review"
    w(f"<title>{esc(title)}</title>")
    w(f"<style>{STYLES}</style>")
    w('</head><body><div class="page">')

    derived = derive(schema, relations)

    _header(w, schema, relations, narrative, system_name)
    _at_a_glance(w, schema, relations)
    _documented(w, schema)
    if narrative:
        _summary(w, narrative)
        _domains(w, narrative, schema, relations)
    _relationship_shape(w, schema, relations, derived)
    _capabilities(w, derived)
    _rules(w, derived, schema)
    _views(w, schema)
    _glossary(w, schema, narrative)
    _scale(w, schema)
    if narrative:
        _risks(w, narrative)
    _limits(w, narrative, schema)
    _questions(
        w,
        narrative["open_questions"] if narrative else derived["questions"],
        interpreted=bool(narrative),
    )
    _inventory(w, schema, relations)
    _footer(w, schema, narrative)

    w("</div></body></html>")

    page = "\n".join(out)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    BUSINESS_REPORT_FILE.write_text(page, encoding="utf-8")

    logger.info(f"Wrote {BUSINESS_REPORT_FILE} ({len(page):,} chars, "
                f"interpretation {'included' if narrative else 'unavailable'})")
    log_audit("business_report", "reported", {
        "interpreted": bool(narrative),
        "tables": len(schema["tables"]),
    })
    return page


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Build the business HTML report")
    parser.add_argument("--name", help="System or client name for the report heading")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    build_business_report(system_name=args.name)
