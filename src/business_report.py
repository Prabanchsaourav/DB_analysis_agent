"""Builds the business-facing report: one self-contained HTML page.

The Markdown report is for engineers. This one is for someone who has to
understand a client's system nobody can explain to them — what the business
does, how it works, and what to ask the client to fill the gaps.

This is a description, not a review. It does not rate the schema, flag risks or
recommend changes. If a client wants that, it lives in the technical report.

Two rules shape the whole file:

* **Self-contained.** Styles are inlined and the diagram is SVG we draw
  ourselves. No fonts, scripts or images are fetched, so the page renders in a
  browser with no internet and survives being emailed as a single file.
* **Facts and analysis are visibly different.** Anything the model concluded is
  marked as such and carries a confidence level. A reader must never have to
  guess which parts the database stated and which parts were worked out.

The page still renders when the analysis stage did not run - it falls back to
the factual sections with a banner explaining what is missing.
"""

import html
import json
import logging
import math
import os
from datetime import datetime
from pathlib import Path

from audit import log_audit

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logger = logging.getLogger("business-report")

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "./output"))
SCHEMA_FILE = OUTPUT_DIR / "schema.json"
RELATIONS_FILE = OUTPUT_DIR / "relations.json"
PROFILE_FILE = OUTPUT_DIR / "profile.json"
NARRATIVE_FILE = OUTPUT_DIR / "narrative.json"
BUSINESS_REPORT_FILE = OUTPUT_DIR / "business_report.html"

CONFIDENCE_LABEL = {
    "high": ("Clear", "conf-high"),
    "medium": ("Probable", "conf-medium"),
    "low": ("Uncertain", "conf-low"),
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
.lifecycle { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 6px 0 0; }
.stage {
  font-size: 12px; background: var(--accent-soft); color: var(--accent);
  border-radius: 999px; padding: 3px 10px; white-space: nowrap;
}
.stage .pct { opacity: .75; margin-left: 4px; }
.arrow { color: var(--muted); font-size: 13px; }
table { width: 100%; border-collapse: collapse; font-size: 14px; margin-bottom: 8px; }
th {
  text-align: left; font-size: 11px; text-transform: uppercase; letter-spacing: .05em;
  color: var(--muted); border-bottom: 1px solid var(--line); padding: 8px 10px;
}
td { border-bottom: 1px solid var(--line); padding: 9px 10px; vertical-align: top; }
td.name { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 13px; white-space: nowrap; }
td.num { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.bar { height: 7px; background: var(--accent); border-radius: 4px; min-width: 2px; }
.process {
  border: 1px solid var(--line); border-radius: 10px; padding: 16px 18px; margin-bottom: 12px;
}
.process h3 { margin: 0 0 6px; }
.process ol { margin: 8px 0 0; padding-left: 20px; }
.process .evidence { font-size: 13px; color: var(--muted); margin: 8px 0 0; }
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
.pdf-button {
  position: fixed; top: 20px; right: 20px; z-index: 10;
  background: var(--accent); color: #fff; border: none; border-radius: 8px;
  padding: 10px 16px; font-size: 14px; font-weight: 600; cursor: pointer;
  box-shadow: 0 2px 8px rgba(20, 24, 31, 0.15);
}
.pdf-button:hover { filter: brightness(1.08); }
@media print {
  .page { padding: 0; max-width: none; }
  h2 { break-after: avoid; }
  .process, .domain { break-inside: avoid; }
  .pdf-button { display: none; }
}
"""


def esc(value):
    return html.escape(str(value if value is not None else ""))


def _rows(table):
    count = (table.get("row_count") or {}).get("value")
    return count if isinstance(count, int) else None


def _is_stale(table):
    return bool((table.get("row_count") or {}).get("stale"))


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
        name = node["name"] if len(node["name"]) <= 26 else node["name"][:24] + "…"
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

def _header(w, schema, relations, profile, narrative, system_name):
    generated = datetime.now().strftime("%d %B %Y")
    w(f"<h1>{esc(system_name)}</h1>")
    w('<p class="lede">Database review · '
      f'{esc(schema["dialect"])} · {len(schema["tables"])} tables · {esc(generated)}</p>')

    w('<div class="note"><strong>How this was produced.</strong> The database was inspected '
      'through a read-only connection: structure — table and column names, types, keys, '
      'relationships — ')
    if profile:
        w('plus an aggregate profile of the data itself, such as how a column\'s values are '
          'distributed and the date range it covers. <strong>No individual record was ever read '
          'or sent anywhere</strong> — only counts, distributions and ranges, and personal or '
          'secret-looking columns were counted but never sampled.')
    else:
        w('with no reading of the data itself.')
    if narrative:
        w(' Sections marked <span class="tag tag-interpreted">Interpreted</span> are conclusions '
          'worked out from that evidence, not statements the database made outright. Each carries '
          'a confidence level.')
    w("</div>")

    if not narrative:
        w('<div class="note warn"><strong>Analysis unavailable.</strong> What follows is the '
          'measured structure only — tables, sizes, documented comments, saved views. The '
          'business description that would normally sit on top of it — what this system is for, '
          'the areas it groups into, the lifecycles its data moves through — could not be '
          'produced this run.</div>')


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


def _summary(w, narrative):
    w('<h2>What this business appears to do '
      '<span class="tag tag-interpreted">Interpreted</span></h2>')
    for paragraph in [p.strip() for p in narrative["system_summary"].split("\n") if p.strip()]:
        w(f"<p>{esc(paragraph)}</p>")
    if narrative.get("business_model"):
        w("<h3>Business model</h3>")
        for paragraph in [p.strip() for p in narrative["business_model"].split("\n") if p.strip()]:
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
        w("<p>These tables could not be placed in a business area from the evidence available. "
          "They are strong candidates for the client conversation.</p>")
        w('<div class="chips">'
          + "".join(f'<span class="chip">{esc(t)}</span>' for t in unassigned)
          + "</div>")
        w("</div>")


def _lifecycle_html(entity, profile):
    """The stages an entity moves through, as a row of stage pills with real shares."""
    states = entity.get("lifecycle_states") or []
    if not states:
        return ""

    shares = {}
    if profile and entity.get("lifecycle_column"):
        facts = ((profile.get("tables") or {}).get(entity["table"]) or {}).get("columns") or {}
        values = (facts.get(entity["lifecycle_column"]) or {}).get("values") or []
        total = sum(v["count"] for v in values) or 1
        shares = {str(v["value"]): round(v["count"] * 100 / total) for v in values}

    pills = []
    for state in states:
        pct = f'<span class="pct">{shares[state]}%</span>' if state in shares else ""
        pills.append(f'<span class="stage">{esc(state)}{pct}</span>')
    return '<div class="lifecycle">' + '<span class="arrow">→</span>'.join(pills) + '</div>'


def _entities(w, narrative, schema, profile):
    entities = narrative.get("entities") or []
    if not entities:
        return
    by_name = {t["name"]: t for t in schema["tables"]}

    w('<h2>Entities and how they move <span class="tag tag-interpreted">Interpreted</span></h2>')
    w("<p>The things this system keeps track of, and — where the data shows a repeating "
      "vocabulary — the states each one moves through, with the real share of records in each.</p>")

    for entity in entities:
        table = by_name.get(entity["table"], {})
        rows = _rows(table)
        w('<div class="domain">')
        w(f'<h3>{esc(entity.get("represents") or entity["table"])} '
          f'{_badge(CONFIDENCE_LABEL, entity.get("confidence", "low"))}</h3>')
        meta = [f'<span class="chip">{esc(entity["table"])}</span>']
        if rows is not None:
            meta.append(f'~{rows:,} records')
        if entity.get("identified_by"):
            meta.append(f'identified by {esc(entity["identified_by"])}')
        w(f'<div class="meta">{" · ".join(meta)}</div>')

        if table.get("comment"):
            w(f'<blockquote class="doc">{esc(table["comment"])}'
              '<span class="src">the developers\' own note</span></blockquote>')

        lifecycle = _lifecycle_html(entity, profile)
        if lifecycle:
            w(lifecycle)
        if entity.get("lifecycle_note"):
            w(f"<p>{esc(entity['lifecycle_note'])}</p>")
        if entity.get("volume_note"):
            w(f'<p class="lede">{esc(entity["volume_note"])}</p>')
        w("</div>")


def _processes(w, processes):
    if not processes:
        return
    w('<h2>How work flows through the system '
      '<span class="tag tag-interpreted">Interpreted</span></h2>')
    w("<p>The sequences that run across entities and areas — this is what the business actually "
      "does, more than any single table.</p>")
    for process in processes:
        w('<div class="process">')
        w(f'<h3>{esc(process["name"])} {_badge(CONFIDENCE_LABEL, process.get("confidence", "low"))}</h3>')
        w(f"<p>{esc(process['description'])}</p>")
        if process.get("steps"):
            w("<ol>" + "".join(f"<li>{esc(step)}</li>" for step in process["steps"]) + "</ol>")
        if process.get("tables"):
            w('<div class="chips">'
              + "".join(f'<span class="chip">{esc(t)}</span>' for t in process["tables"])
              + "</div>")
        if process.get("evidence"):
            w(f'<p class="evidence"><strong>Based on:</strong> {esc(process["evidence"])}</p>')
        w("</div>")


def _actors(w, actors):
    if not actors:
        return
    w('<h2>Who uses this <span class="tag tag-interpreted">Interpreted</span></h2>')
    w('<ul class="plain">')
    for actor in actors:
        w(f"<li><b>{esc(actor['name'])}</b> — {esc(actor['description'])}")
        if actor.get("evidence"):
            w(f' <span class="lede">({esc(actor["evidence"])})</span>')
        w("</li>")
    w("</ul>")


def _activity(w, narrative, schema):
    activity = narrative.get("activity") or {}
    if not activity.get("summary") and not activity.get("live_areas") \
            and not activity.get("dormant_areas"):
        return
    w('<h2>What is still running <span class="tag tag-interpreted">Interpreted</span></h2>')
    if activity.get("period_covered"):
        w(f'<p class="lede">Data observed covers: {esc(activity["period_covered"])}</p>')
    if activity.get("summary"):
        w(f"<p>{esc(activity['summary'])}</p>")
    if activity.get("live_areas"):
        w(f"<p><strong>Still active:</strong> {esc(', '.join(activity['live_areas']))}</p>")
    if activity.get("dormant_areas"):
        w(f"<p><strong>Looks dormant:</strong> {esc(', '.join(activity['dormant_areas']))}</p>")


def _documented(w, schema):
    """Comments the original developers left, quoted verbatim.

    On a handover this is the only first-hand explanation that exists anywhere,
    so it goes near the top and outranks anything worked out from the evidence.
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
    w("<p>Notes left inside the database itself. These are first-hand, so where they disagree "
      "with anything else in this report, believe these.</p>")

    for table in sorted(tables + views, key=lambda t: t["name"]):
        w(f'<blockquote class="doc">{esc(table["comment"])}'
          f'<span class="src">on <code>{esc(table["name"])}</code></span></blockquote>')
    for table_name, column_name, comment in sorted(columns):
        w(f'<blockquote class="doc">{esc(comment)}'
          f'<span class="src">on <code>{esc(table_name)}.{esc(column_name)}</code></span>'
          "</blockquote>")


def _relationship_shape(w, schema, relations):
    """The shape of the graph, with each kind named rather than implied."""
    counts = {"1-1": 0, "1-N": 0, "M-N": 0}
    for relation in relations["relationships"]:
        if relation["kind"] == "declared" and relation["cardinality"] in counts:
            counts[relation["cardinality"]] += 1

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


def _glossary(w, schema, narrative):
    """Table purposes plus the client's own vocabulary, side by side."""
    glossary = narrative["glossary"] if narrative else {}
    area_of = {}
    if narrative:
        for domain in narrative["domains"]:
            for table in domain["tables"]:
                area_of[table] = domain["name"]

    if narrative:
        w("<h2>What each table holds</h2>")
        w('<p>One line per table. <span class="tag tag-interpreted">Interpreted</span> — the '
          'purpose is worked out from the evidence; the size is measured.</p>')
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

    terms = narrative.get("terms") if narrative else None
    if terms:
        w("<h3>The client's own terms</h3>")
        w("<table><thead><tr><th>Term</th><th>Meaning</th><th>Where it appears</th>"
          "</tr></thead><tbody>")
        for term in terms:
            w(f'<tr><td class="name">{esc(term["term"])}</td>'
              f'<td>{esc(term["meaning"])}</td>'
              f'<td>{esc(term.get("where", ""))}</td></tr>')
        w("</tbody></table>")


def _scale(w, schema):
    sized = [(t["name"], _rows(t)) for t in schema["tables"] if _rows(t)]
    empty = [t["name"] for t in schema["tables"] if _rows(t) == 0]
    if not sized and not empty:
        return

    w('<h2>Where the volume is <span class="tag tag-fact">Measured</span></h2>')
    w("<p>Record counts come from the database's own statistics or an exact count where the "
      "profiler ran. They are accurate enough to compare tables against each other.</p>")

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


def _limits(w, narrative, schema, profile):
    """What is genuinely unknown - never a criticism, just a boundary."""
    w("<h2>What could not be determined</h2>")
    w("<p>Some things are outside what this review can establish from structure and aggregates "
      "alone, and would need the client's own input:</p>")
    w('<ul class="plain">')
    w("<li>What any unclearly-named column really contains beyond what its data profile shows.</li>")
    w("<li>Anything held outside this database — files, other systems, or logic living in the "
      "application code.</li>")

    if profile:
        withheld = profile.get("sensitive_columns_withheld", 0)
        if withheld:
            w(f"<li>{withheld} column(s) hold data classified as personal or secret. Their "
              "values were never read, so nothing here can say what they actually contain.</li>")
    else:
        w("<li>No data was read at all for this run — everything above rests on structure "
          "alone.</li>")

    stale = [t["name"] for t in schema["tables"] if _is_stale(t)]
    if stale:
        w(f"<li>The record counts for {esc(', '.join(sorted(stale)))} come from statistics the "
          "database has not refreshed recently, so they may be out of date.</li>")
    for note in schema.get("access_notes", []):
        w(f"<li>{esc(note)}</li>")

    if narrative:
        verification = narrative.get("verification", {})
        if verification.get("tables_not_described"):
            names = ", ".join(verification["tables_not_described"])
            w(f"<li>The purpose of these tables could not be worked out at all: {esc(names)}.</li>")
        if verification.get("invented_lifecycle_states"):
            w("<li>The analysis named a state that does not appear in the data for the column "
              "in question; it was removed before this report was produced.</li>")
    w("</ul>")


def _questions(w, questions, interpreted):
    if not questions:
        return
    tag = ' <span class="tag tag-interpreted">Interpreted</span>' if interpreted else ""
    w(f"<h2>Questions for the client{tag}</h2>")
    w("<p>The fastest way to close the gaps above. Each is something the evidence cannot answer "
      "but someone at the client almost certainly can.</p>")
    w('<ol class="questions">')
    for question in questions:
        w(f"<li>{esc(question['question'])}<span class='why'>{esc(question['why'])}</span></li>")
    w("</ol>")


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


def _footer(w, schema, profile, narrative):
    w("<footer>")
    w(f"<p>Generated {esc(datetime.now().strftime('%d %B %Y at %H:%M'))} from a read-only "
      f"inspection of the {esc(schema['dialect'])} database. Structure captured "
      f"{esc(schema['extracted_at'][:19].replace('T', ' '))}"
      + (f", data profiled {esc(profile['generated_at'][:19].replace('T', ' '))}" if profile else "")
      + ".</p>")
    if narrative:
        usage = narrative.get("usage", {})
        verification = narrative.get("verification", {})
        w(f"<p>Business analysis produced by {esc(narrative['model'])} in "
          f"{narrative.get('passes', 0)} passes, then checked automatically against the real "
          f"schema and data. Described {verification.get('tables_described', 0)} of "
          f"{verification.get('tables_total', len(schema['tables']))} tables"
          + (f", verified {verification['lifecycles_verified']} lifecycle(s) against the actual "
             "data" if verification.get("lifecycles_verified") else "")
          + f". Cost ${usage.get('estimated_cost_usd', 0):.2f}.</p>")
        w("<p>Interpreted sections are analysis, not statements from the client, and should be "
          "confirmed with them before being relied upon.</p>")
    w("</footer>")


def build_business_report(schema=None, relations=None, profile=None, narrative=None,
                          system_name=None):
    schema = schema or json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    relations = relations or json.loads(RELATIONS_FILE.read_text(encoding="utf-8"))
    if profile is None and PROFILE_FILE.exists():
        profile = json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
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
    w('</head><body>')
    w('<button class="pdf-button" onclick="window.print()">Download as PDF</button>')
    w('<div class="page">')

    _header(w, schema, relations, profile, narrative, system_name)
    _at_a_glance(w, schema, relations)
    if narrative:
        _summary(w, narrative)
        _domains(w, narrative, schema, relations)
        _entities(w, narrative, schema, profile)
        _processes(w, narrative.get("processes"))
        _actors(w, narrative.get("actors"))
        _activity(w, narrative, schema)
    _documented(w, schema)
    _relationship_shape(w, schema, relations)
    _views(w, schema)
    _glossary(w, schema, narrative)
    _scale(w, schema)
    _limits(w, narrative, schema, profile)
    _questions(w, narrative["open_questions"] if narrative else [], interpreted=bool(narrative))
    _inventory(w, schema, relations)
    _footer(w, schema, profile, narrative)

    w("</div></body></html>")

    page = "\n".join(out)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    BUSINESS_REPORT_FILE.write_text(page, encoding="utf-8")

    logger.info(f"Wrote {BUSINESS_REPORT_FILE} ({len(page):,} chars, "
                f"profiled {'yes' if profile else 'no'}, "
                f"analysis {'included' if narrative else 'unavailable'})")
    log_audit("business_report", "reported", {
        "profiled": bool(profile),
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
