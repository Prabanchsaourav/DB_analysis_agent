"""Step 4: schema.json + relations.json (+ findings.json) -> report.md.

report.md is the deliverable - the thing you actually hand to someone. The JSON
files stay next to it for tooling.

By default the report covers the table structure and the relationships between
tables. When ENABLE_ANALYSIS is on it also carries the design findings and the
data-classification section, and every column the PII classifier flagged is
masked so the file is safe to circulate - the unmasked detail stays in
schema.json, which is gitignored. Pass --no-redact when you need the real names.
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
logger = logging.getLogger("report-builder")

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "./output"))
SCHEMA_FILE = OUTPUT_DIR / "schema.json"
RELATIONS_FILE = OUTPUT_DIR / "relations.json"
FINDINGS_FILE = OUTPUT_DIR / "findings.json"
REPORT_FILE = OUTPUT_DIR / "report.md"

SEVERITY_LABEL = {
    "high": "HIGH",
    "medium": "MEDIUM",
    "low": "LOW",
    "info": "INFO",
}


def _build_masks(pii_inventory):
    """{(table, column): 'redacted_contact_1'} - unique, and safe inside Mermaid."""
    masks = {}
    counters = {}
    for entry in pii_inventory["columns"]:
        key = (entry["table"], entry["category"])
        counters[key] = counters.get(key, 0) + 1
        masks[(entry["table"], entry["column"])] = f"redacted_{entry['category']}_{counters[key]}"
    return masks


def _mask_text(text, masks):
    """Replaces flagged column names wherever they appear in free text."""
    if not text or not masks:
        return text
    for (_, column), replacement in masks.items():
        text = re.sub(rf"\b{re.escape(column)}\b", replacement, text)
    return text


def _mask_column(table_name, column_name, masks):
    return masks.get((table_name, column_name), column_name)


def _row_count_label(row_count):
    if not row_count or row_count.get("value") is None:
        return "unknown"
    value = f"{row_count['value']:,}"
    return f"~{value} (estimate)" if row_count.get("method") == "estimate" else f"{value} (exact)"


def _write_findings(w, findings, masks):
    w("## Findings")
    w("")
    if not findings["findings"]:
        w("No findings. The schema passed every rule.")
        w("")
    for level in ["high", "medium", "low", "info"]:
        bucket = [f for f in findings["findings"] if f["severity"] == level]
        if not bucket:
            continue
        w(f"### {SEVERITY_LABEL[level]} ({len(bucket)})")
        w("")
        for finding in bucket:
            location = finding["table"] or "schema"
            w(f"**`{finding['rule']}` \u2014 {location}**")
            w("")
            w(f"{_mask_text(finding['message'], masks)}")
            w("")
            w(f"*Why it matters:* {_mask_text(finding['why'], masks)}")
            w("")
            w(f"*Suggested fix:* {_mask_text(finding['suggestion'], masks)}")
            w("")


def _write_data_classification(w, inventory, masks):
    w("## Data classification")
    w("")
    if inventory["columns"]:
        w(f"{inventory['column_count']} column(s) across {inventory['table_count']} table(s) "
          "look like personal or sensitive data. Classification is based on column names and "
          "types only - review it, do not trust it blindly.")
        w("")
        w("| Table | Column | Category | Confidence | Protected |")
        w("| --- | --- | --- | --- | --- |")
        for entry in inventory["columns"]:
            w(f"| {entry['table']} | {_mask_column(entry['table'], entry['column'], masks)} "
              f"| {entry['category']} | {entry['confidence']} "
              f"| {'yes' if entry['protected'] else 'no'} |")
        w("")
    else:
        w("No columns matched the sensitive-data patterns.")
        w("")


def build_report(schema=None, relations=None, findings=None, redact=None,
                 include_analysis=None):
    schema = schema or json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    relations = relations or json.loads(RELATIONS_FILE.read_text(encoding="utf-8"))

    if include_analysis is None:
        include_analysis = os.getenv("ENABLE_ANALYSIS", "false").lower() == "true"

    if include_analysis and findings is None and FINDINGS_FILE.exists():
        findings = json.loads(FINDINGS_FILE.read_text(encoding="utf-8"))
    if not include_analysis:
        findings = None

    if redact is None:
        redact = os.getenv("REPORT_REDACT_PII", "true").lower() == "true"
    # Masking is driven by the classifier, so it only applies when the analysis
    # section is part of the report.
    masks = _build_masks(findings["pii_inventory"]) if (findings and redact) else {}

    out = []
    w = out.append

    # --- header ------------------------------------------------------------
    w("# Database Analysis Report")
    w("")
    w(f"- **Source**: {schema['source']} ({schema['dialect']})")
    w(f"- **Schemas**: {', '.join(str(s) for s in schema['schemas'])}")
    w(f"- **Extracted**: {schema['extracted_at']}")
    w(f"- **Report generated**: {datetime.now().isoformat(timespec='seconds')}")
    w(f"- **Tables**: {len(schema['tables'])} · **Views**: {len(schema['views'])}")
    w("")
    w("> This analysis reads database metadata only. No table rows were read; row counts come "
      "from the database's own catalog estimates unless marked *exact*.")
    if masks:
        w(">")
        w("> Column names classified as personal or sensitive data are masked as "
          "`redacted_<category>_<n>`. The unmasked schema is in `output/schema.json`.")
    w("")

    # --- summary -----------------------------------------------------------
    w("## Summary")
    w("")
    if findings:
        summary = findings["summary"]
        w("| Severity | Findings |")
        w("| --- | --- |")
        for level in ["high", "medium", "low", "info"]:
            w(f"| {SEVERITY_LABEL[level]} | {summary.get(level, 0)} |")
        w(f"| **Total** | **{findings['finding_count']}** |")
        w("")
    w(f"- Tables: **{len(schema['tables'])}**")
    w(f"- Declared relationships: **{relations['declared_count']}**")
    w(f"- Relationships implied by naming but not enforced: **{relations['implied_count']}**")
    w(f"- Junction (many-to-many) tables: **{len(relations['junction_tables'])}**")
    w(f"- Tables with no relationships: **{len(relations['orphan_tables'])}**")
    w(f"- Foreign key cycles: **{len(relations['cycles'])}**")
    if findings:
        w(f"- Columns classified as personal/sensitive: "
          f"**{findings['pii_inventory']['column_count']}**")
    w("")

    # --- findings ----------------------------------------------------------
    if findings:
        _write_findings(w, findings, masks)
    # --- relationships -----------------------------------------------------
    w("## Relationships")
    w("")
    if relations["relationships"]:
        w("| From | Columns | To | Cardinality | Enforced |")
        w("| --- | --- | --- | --- | --- |")
        for relation in relations["relationships"]:
            columns = ", ".join(
                _mask_column(relation["from_table"], c, masks) for c in relation["from_columns"]
            )
            enforced = "yes" if relation["kind"] == "declared" else f"**no** ({relation['confidence']} confidence)"
            w(f"| {relation['from_table']} | {columns} | {relation['to_table']} "
              f"| {relation['cardinality']} | {enforced} |")
        w("")
    else:
        w("No relationships found.")
        w("")

    if relations["junction_tables"]:
        w(f"**Junction tables (many-to-many):** {', '.join(relations['junction_tables'])}")
        w("")
    if relations["self_references"]:
        w(f"**Self-referencing tables:** {', '.join(relations['self_references'])}")
        w("")
    if relations["orphan_tables"]:
        w(f"**Tables with no relationships:** {', '.join(relations['orphan_tables'])}")
        w("")
    if relations["cycles"]:
        w("**Foreign key cycles:**")
        w("")
        for cycle in relations["cycles"]:
            w(f"- {' -> '.join(cycle)}")
        w("")
    if relations["hubs"]:
        w("**Most connected tables:**")
        w("")
        for hub in relations["hubs"]:
            w(f"- `{hub['table']}` — referenced by {hub['referenced_by']}, "
              f"references {hub['references']}")
        w("")

    # --- ERD ---------------------------------------------------------------
    w("## Entity relationship diagram")
    w("")
    w("```mermaid")
    w(_mask_text(relations["erd_mermaid"], masks).rstrip())
    w("```")
    w("")

    # --- PII inventory -----------------------------------------------------
    if findings:
        _write_data_classification(w, findings["pii_inventory"], masks)

    # --- table detail ------------------------------------------------------
    w("## Tables")
    w("")
    findings_by_table = {}
    for finding in (findings["findings"] if findings else []):
        findings_by_table.setdefault(finding["table"], []).append(finding["rule"])
    for table in sorted(schema["tables"], key=lambda t: t["name"]):
        fk_columns = {c for fk in table["foreign_keys"] for c in fk["columns"]}
        w(f"### `{table['name']}`")
        w("")
        w(f"Rows: {_row_count_label(table.get('row_count'))} · "
          f"Columns: {len(table['columns'])} · "
          f"Primary key: {', '.join(table['primary_key']) or '**none**'}")
        if table.get("comment"):
            w("")
            w(f"> {table['comment']}")
        w("")
        w("| Column | Type | Null | Default | Key |")
        w("| --- | --- | --- | --- | --- |")
        for column in table["columns"]:
            key = []
            if column["name"] in table["primary_key"]:
                key.append("PK")
            if column["name"] in fk_columns:
                key.append("FK")
            w(f"| {_mask_column(table['name'], column['name'], masks)} | {column['type']} "
              f"| {'yes' if column['nullable'] else 'no'} | {column['default'] or ''} "
              f"| {', '.join(key)} |")
        w("")

        if table["foreign_keys"]:
            for fk in table["foreign_keys"]:
                w(f"- FK: ({', '.join(fk['columns'])}) -> {fk['referred_table']}"
                  f"({', '.join(fk['referred_columns'])})")
            w("")
        if table.get("indexes"):
            for index in table["indexes"]:
                unique = "unique " if index["unique"] else ""
                w(f"- {unique}index `{index['name']}` on ({', '.join(index['columns'])})")
            w("")
        if findings_by_table.get(table["name"]):
            w(f"- Findings: {', '.join(sorted(set(findings_by_table[table['name']])))}")
            w("")

    if schema["views"]:
        w("## Views")
        w("")
        for view in sorted(schema["views"], key=lambda v: v["name"]):
            w(f"- `{view['name']}` ({len(view['columns'])} columns)")
        w("")

    report = "\n".join(out)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.write_text(report, encoding="utf-8")

    logger.info(f"Wrote {REPORT_FILE} ({len(report):,} chars, "
                f"analysis {'on' if findings else 'off'}, masking {'on' if masks else 'off'})")
    log_audit("report_builder", "reported", {
        "analysis": bool(findings),
        "redacted": bool(masks),
        "findings": findings["finding_count"] if findings else None,
    })
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build report.md from the analysis output")
    parser.add_argument("--analyze", action="store_true",
                        help="Include the design findings and data classification sections")
    parser.add_argument("--no-redact", action="store_true",
                        help="Include real column names for flagged sensitive data")
    args = parser.parse_args()
    build_report(redact=False if args.no_redact else None,
                 include_analysis=True if args.analyze else None)
