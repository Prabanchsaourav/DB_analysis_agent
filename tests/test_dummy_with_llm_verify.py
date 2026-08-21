"""Test the DB Analysis Agent with dummy data and verify results via an independent LLM.

Usage:
    python tests/test_dummy_with_llm_verify.py

This script:
1. Backs up existing output/ artifacts
2. Runs the full pipeline (extraction -> relation mapping -> rule engine -> reports)
   against a dummy Healthcare DDL
3. Sends the DDL + pipeline output to an independent LLM for cross-verification
4. Produces a verification_report.md with correct/incorrect/missed findings
5. Restores the original output/ artifacts
"""

import json
import logging
import os
import shutil
import sys
import textwrap
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Environment setup — MUST happen before any pipeline imports
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
TESTS_DIR = PROJECT_ROOT / "tests"
OUTPUT_DIR = PROJECT_ROOT / "output"
BACKUP_DIR = OUTPUT_DIR / "backup_before_dummy"
DUMMY_DDL = TESTS_DIR / "dummy_healthcare.sql"

# Override env vars before importing pipeline modules
os.environ["OUTPUT_DIR"] = str(OUTPUT_DIR)
os.environ["INPUT_MODE"] = "ddl"
os.environ["DDL_FILE"] = str(DUMMY_DDL)
os.environ["DDL_DIALECT"] = "postgres"
os.environ["ENABLE_ANALYSIS"] = "true"
os.environ["ENABLE_LLM"] = "false"
os.environ["EXACT_ROW_COUNTS"] = "false"
os.environ["DB_SCHEMAS"] = ""

sys.path.insert(0, str(SRC_DIR))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
    force=True,
)
logger = logging.getLogger("dummy-test")

# ---------------------------------------------------------------------------
# Known planted issues — the ground truth for verification
# ---------------------------------------------------------------------------
PLANTED_ISSUES = {
    "no-primary-key": {
        "description": "billing table has no primary key",
        "expected_tables": ["billing"],
    },
    "plaintext-secret": {
        "description": "staff.password is a credential stored in a readable column",
        "expected_tables": ["staff"],
    },
    "duplicate-index": {
        "description": "appointments has duplicate indexes on patient_id",
        "expected_tables": ["appointments"],
    },
    "implied-fk:insurance_claims.patient_id": {
        "description": "insurance_claims.patient_id has no FK constraint but looks like a reference to patients",
        "expected_tables": ["insurance_claims"],
    },
    "implied-fk:staff.department_id": {
        "description": "staff.department_id has no FK constraint but looks like a reference to departments",
        "expected_tables": ["staff"],
    },
    "orphan-table": {
        "description": "audit_logs is completely standalone with no relationships",
        "expected_tables": ["audit_logs"],
    },
    "pii:patients.ssn": {
        "description": "patients.ssn is identity PII",
        "expected_tables": ["patients"],
    },
    "pii:patients.email": {
        "description": "patients.email is contact PII",
        "expected_tables": ["patients"],
    },
    "pii:patients.date_of_birth": {
        "description": "patients.date_of_birth is identity PII",
        "expected_tables": ["patients"],
    },
    "pii:billing.card_number": {
        "description": "billing.card_number is financial PII",
        "expected_tables": ["billing"],
    },
    "pii:billing.account_number": {
        "description": "billing.account_number is financial PII",
        "expected_tables": ["billing"],
    },
    "pii:lab_results.blood_group": {
        "description": "lab_results.blood_group is health PII",
        "expected_tables": ["lab_results"],
    },
    "junction-table": {
        "description": "doctor_specialties is a junction/M-N table",
        "expected_tables": ["doctor_specialties"],
    },
    "no-timestamps:billing": {
        "description": "billing has no created_at/updated_at columns",
        "expected_tables": ["billing"],
    },
    "no-timestamps:insurance_claims": {
        "description": "insurance_claims has no created_at/updated_at columns",
        "expected_tables": ["insurance_claims"],
    },
    "nullable-fk:prescriptions.medical_record_id": {
        "description": "prescriptions.medical_record_id is a nullable FK",
        "expected_tables": ["prescriptions"],
    },
}


# ---------------------------------------------------------------------------
# Backup / Restore
# ---------------------------------------------------------------------------
def backup_output():
    """Move existing output files to a backup directory."""
    if BACKUP_DIR.exists():
        shutil.rmtree(BACKUP_DIR)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    for item in OUTPUT_DIR.iterdir():
        if item.name == "backup_before_dummy" or item.name == "verification_report.md":
            continue
        dest = BACKUP_DIR / item.name
        if item.is_file():
            shutil.copy2(item, dest)
        elif item.is_dir():
            shutil.copytree(item, dest)
    logger.info(f"Backed up {len(list(BACKUP_DIR.iterdir()))} items to {BACKUP_DIR}")


def restore_output():
    """Restore the backed-up files, preserving the verification report."""
    if not BACKUP_DIR.exists():
        logger.warning("No backup found — skipping restore")
        return

    # Save verification report if it exists
    verification = OUTPUT_DIR / "verification_report.md"
    verification_content = None
    if verification.exists():
        verification_content = verification.read_text(encoding="utf-8")

    # Clear current output (except backup dir and verification report)
    for item in OUTPUT_DIR.iterdir():
        if item.name in ("backup_before_dummy", "verification_report.md"):
            continue
        if item.is_file():
            item.unlink()
        elif item.is_dir():
            shutil.rmtree(item)

    # Copy backup files back
    for item in BACKUP_DIR.iterdir():
        dest = OUTPUT_DIR / item.name
        if item.is_file():
            shutil.copy2(item, dest)
        elif item.is_dir():
            shutil.copytree(item, dest)

    # Restore verification report
    if verification_content:
        verification.write_text(verification_content, encoding="utf-8")

    shutil.rmtree(BACKUP_DIR)
    logger.info("Restored original output files")


# ---------------------------------------------------------------------------
# Pipeline execution
# ---------------------------------------------------------------------------
def run_pipeline():
    """Run extraction -> relation mapping -> analysis against the dummy DDL."""
    from schema_extractor import extract
    from relation_mapper import map_relations
    from schema_analyzer import analyze
    from report_builder import build_report

    logger.info("=" * 70)
    logger.info("STAGE 1: Extracting schema from dummy DDL")
    logger.info("=" * 70)
    schema = extract("ddl")
    logger.info(f"  Extracted {len(schema['tables'])} tables")

    logger.info("=" * 70)
    logger.info("STAGE 2: Mapping relationships")
    logger.info("=" * 70)
    relations = map_relations(schema)
    logger.info(
        f"  {relations['declared_count']} declared, "
        f"{relations['implied_count']} implied relationships"
    )

    logger.info("=" * 70)
    logger.info("STAGE 3: Running rule engine")
    logger.info("=" * 70)
    findings = analyze(schema, relations)
    logger.info(f"  {findings['finding_count']} findings")

    logger.info("=" * 70)
    logger.info("STAGE 4: Building report")
    logger.info("=" * 70)
    report = build_report(schema, relations, findings, redact=True, include_analysis=True)
    logger.info(f"  Report length: {len(report)} chars")

    return {
        "schema": schema,
        "relations": relations,
        "findings": findings,
        "report": report,
    }


# ---------------------------------------------------------------------------
# Result summary for the verifier
# ---------------------------------------------------------------------------
def build_result_summary(result):
    """Compress pipeline results into a structured summary for the verifier."""
    schema = result["schema"]
    relations = result["relations"]
    findings = result["findings"]

    tables_summary = []
    for t in schema["tables"]:
        tables_summary.append({
            "name": t["name"],
            "columns": [c["name"] for c in t["columns"]],
            "column_types": {c["name"]: c["type"] for c in t["columns"]},
            "primary_key": t["primary_key"],
            "foreign_keys": [
                {
                    "columns": fk["columns"],
                    "referred_table": fk["referred_table"],
                    "referred_columns": fk["referred_columns"],
                }
                for fk in t["foreign_keys"]
            ],
            "index_count": len(t.get("indexes", [])),
        })

    relationships_summary = []
    for r in relations["relationships"]:
        relationships_summary.append({
            "from_table": r["from_table"],
            "from_columns": r["from_columns"],
            "to_table": r["to_table"],
            "kind": r["kind"],
            "cardinality": r["cardinality"],
            "confidence": r.get("confidence", "unknown"),
        })

    findings_summary = []
    for f in findings["findings"]:
        findings_summary.append({
            "rule": f["rule"],
            "severity": f["severity"],
            "table": f["table"],
            "columns": f.get("columns", []),
            "message": f["message"],
        })

    pii_summary = []
    for e in findings.get("pii_inventory", {}).get("columns", []):
        pii_summary.append({
            "table": e["table"],
            "column": e["column"],
            "category": e["category"],
            "confidence": e["confidence"],
            "severity": e["severity"],
        })

    return {
        "table_count": len(schema["tables"]),
        "tables": tables_summary,
        "declared_relationships": relations["declared_count"],
        "implied_relationships": relations["implied_count"],
        "relationships": relationships_summary,
        "junction_tables": relations["junction_tables"],
        "orphan_tables": relations["orphan_tables"],
        "cycles": relations["cycles"],
        "finding_count": findings["finding_count"],
        "findings_by_rule": findings.get("by_rule", {}),
        "findings": findings_summary,
        "pii_inventory": pii_summary,
    }


# ---------------------------------------------------------------------------
# LLM Verification
# ---------------------------------------------------------------------------
VERIFIER_SYSTEM_PROMPT = """You are a senior database architect performing an independent audit.
You are given:
1. A SQL DDL schema (the ground truth)
2. The output of an automated database analysis tool that analysed this DDL

Your job is to verify every claim the tool made. For each finding, determine if it is
CORRECT, INCORRECT, or PARTIALLY_CORRECT.

Also identify anything the tool MISSED that a competent database review would catch.

Be thorough and precise. Reference specific table and column names."""

VERIFICATION_SCHEMA = {
    "type": "object",
    "properties": {
        "overall_assessment": {"type": "string"},
        "accuracy_score": {
            "type": "number",
            "description": "Percentage of correct findings out of total (0-100)",
        },
        "verified_findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "rule": {"type": "string"},
                    "table": {"type": "string"},
                    "tool_message": {"type": "string"},
                    "verdict": {
                        "type": "string",
                        "enum": ["CORRECT", "INCORRECT", "PARTIALLY_CORRECT"],
                    },
                    "explanation": {"type": "string"},
                },
                "required": ["rule", "table", "verdict", "explanation"],
                "additionalProperties": False,
            },
        },
        "missed_issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "issue": {"type": "string"},
                    "table": {"type": "string"},
                    "severity": {"type": "string"},
                    "explanation": {"type": "string"},
                },
                "required": ["issue", "table", "explanation"],
                "additionalProperties": False,
            },
        },
        "relationship_accuracy": {
            "type": "object",
            "properties": {
                "correct_count": {"type": "integer"},
                "incorrect_count": {"type": "integer"},
                "notes": {"type": "string"},
            },
            "required": ["correct_count", "incorrect_count", "notes"],
            "additionalProperties": False,
        },
        "pii_accuracy": {
            "type": "object",
            "properties": {
                "correct_count": {"type": "integer"},
                "incorrect_count": {"type": "integer"},
                "missed_count": {"type": "integer"},
                "notes": {"type": "string"},
            },
            "required": ["correct_count", "incorrect_count", "missed_count", "notes"],
            "additionalProperties": False,
        },
    },
    "required": [
        "overall_assessment",
        "accuracy_score",
        "verified_findings",
        "missed_issues",
        "relationship_accuracy",
        "pii_accuracy",
    ],
    "additionalProperties": False,
}


def build_verification_prompt(ddl_text, result_summary):
    """Build the prompt for the verifier LLM."""
    return textwrap.dedent(f"""\
    ## SQL Schema (Ground Truth)

    ```sql
    {ddl_text}
    ```

    ## Automated Analysis Tool Output

    ### Tables Found ({result_summary['table_count']} total)
    {json.dumps(result_summary['tables'], indent=2)}

    ### Relationships
    - Declared: {result_summary['declared_relationships']}
    - Implied: {result_summary['implied_relationships']}
    - Junction tables: {json.dumps(result_summary['junction_tables'])}
    - Orphan tables: {json.dumps(result_summary['orphan_tables'])}
    - Cycles: {json.dumps(result_summary['cycles'])}

    Detailed relationships:
    {json.dumps(result_summary['relationships'], indent=2)}

    ### Design Findings ({result_summary['finding_count']} total)
    Breakdown by rule: {json.dumps(result_summary['findings_by_rule'], indent=2)}

    Individual findings:
    {json.dumps(result_summary['findings'], indent=2)}

    ### PII/Sensitive Data Classification
    {json.dumps(result_summary['pii_inventory'], indent=2)}

    ---

    Now verify every claim above against the SQL schema. For each finding, state
    whether it is CORRECT, INCORRECT, or PARTIALLY_CORRECT. Then list any issues
    the tool MISSED. Finally, give an overall accuracy score (0-100).
    """)


def call_verifier_llm(ddl_text, result_summary):
    """Call the Anthropic API to verify the pipeline output."""
    try:
        import anthropic
    except ImportError:
        logger.error("anthropic package not installed — cannot run LLM verification")
        return None

    api_key = os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")
    if not api_key:
        logger.error("No Anthropic API key found — cannot run LLM verification")
        return None

    client = anthropic.Anthropic()
    prompt = build_verification_prompt(ddl_text, result_summary)
    model = os.getenv("LLM_MODEL", "claude-sonnet-4-20250514")

    logger.info(f"Calling verifier LLM ({model})...")
    logger.info(f"Prompt length: {len(prompt)} chars")

    try:
        response = client.messages.create(
            model=model,
            max_tokens=16000,
            system=[{"type": "text", "text": VERIFIER_SYSTEM_PROMPT}],
            messages=[{"role": "user", "content": prompt}],
            output_config={
                "format": {"type": "json_schema", "schema": VERIFICATION_SCHEMA},
            },
        )
    except Exception as exc:
        logger.error(f"LLM verification call failed: {exc}")
        return None

    text = next(block.text for block in response.content if block.type == "text")
    result = json.loads(text)

    usage = response.usage
    logger.info(
        f"Verifier response: {usage.input_tokens} input, "
        f"{usage.output_tokens} output tokens"
    )
    return result


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------
def generate_verification_report(verification, result_summary, planted_issues):
    """Generate the verification_report.md artifact."""
    lines = []
    lines.append("# 🔍 Dummy Data Verification Report")
    lines.append("")
    lines.append(f"**Generated**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"**Schema**: Healthcare Management System (dummy)")
    lines.append(f"**Tables analysed**: {result_summary['table_count']}")
    lines.append(f"**Total findings**: {result_summary['finding_count']}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # Overall assessment
    lines.append("## 📊 Overall Assessment")
    lines.append("")
    score = verification.get("accuracy_score", 0)
    emoji = "🟢" if score >= 80 else "🟡" if score >= 60 else "🔴"
    lines.append(f"**Accuracy Score**: {emoji} **{score}%**")
    lines.append("")
    lines.append(verification.get("overall_assessment", "N/A"))
    lines.append("")

    # Verified findings
    lines.append("---")
    lines.append("")
    lines.append("## ✅ Finding Verification")
    lines.append("")
    lines.append("| # | Rule | Table | Verdict | Explanation |")
    lines.append("|---|------|-------|---------|-------------|")

    correct_count = 0
    incorrect_count = 0
    partial_count = 0

    for i, f in enumerate(verification.get("verified_findings", []), 1):
        verdict = f.get("verdict", "UNKNOWN")
        if verdict == "CORRECT":
            icon = "✅"
            correct_count += 1
        elif verdict == "INCORRECT":
            icon = "❌"
            incorrect_count += 1
        elif verdict == "PARTIALLY_CORRECT":
            icon = "⚠️"
            partial_count += 1
        else:
            icon = "❓"

        rule = f.get("rule", "N/A")
        table = f.get("table", "N/A")
        explanation = f.get("explanation", "").replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {i} | `{rule}` | `{table}` | {icon} {verdict} | {explanation} |")

    lines.append("")
    lines.append(f"**Summary**: {correct_count} correct, {partial_count} partially correct, "
                 f"{incorrect_count} incorrect out of {correct_count + partial_count + incorrect_count} verified")
    lines.append("")

    # Missed issues
    missed = verification.get("missed_issues", [])
    if missed:
        lines.append("---")
        lines.append("")
        lines.append("## ⚠️ Issues Missed by the Tool")
        lines.append("")
        lines.append("| # | Issue | Table | Severity | Explanation |")
        lines.append("|---|-------|-------|----------|-------------|")
        for i, m in enumerate(missed, 1):
            issue = m.get("issue", "N/A").replace("|", "\\|")
            table = m.get("table", "N/A")
            severity = m.get("severity", "N/A")
            explanation = m.get("explanation", "").replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {i} | {issue} | `{table}` | {severity} | {explanation} |")
        lines.append("")

    # Relationship accuracy
    rel = verification.get("relationship_accuracy", {})
    lines.append("---")
    lines.append("")
    lines.append("## 🔗 Relationship Detection Accuracy")
    lines.append("")
    lines.append(f"- **Correct**: {rel.get('correct_count', 'N/A')}")
    lines.append(f"- **Incorrect**: {rel.get('incorrect_count', 'N/A')}")
    lines.append(f"- **Notes**: {rel.get('notes', 'N/A')}")
    lines.append("")

    # PII accuracy
    pii = verification.get("pii_accuracy", {})
    lines.append("---")
    lines.append("")
    lines.append("## 🔒 PII Classification Accuracy")
    lines.append("")
    lines.append(f"- **Correct**: {pii.get('correct_count', 'N/A')}")
    lines.append(f"- **Incorrect**: {pii.get('incorrect_count', 'N/A')}")
    lines.append(f"- **Missed**: {pii.get('missed_count', 'N/A')}")
    lines.append(f"- **Notes**: {pii.get('notes', 'N/A')}")
    lines.append("")

    # Planted issues check
    lines.append("---")
    lines.append("")
    lines.append("## 🎯 Planted Issues Detection")
    lines.append("")
    lines.append("These issues were deliberately planted in the dummy schema:")
    lines.append("")
    lines.append("| Planted Issue | Expected Table | Detected? |")
    lines.append("|---------------|----------------|-----------|")

    for issue_key, issue_info in planted_issues.items():
        # Check if found in the pipeline results
        detected = _check_planted_issue(issue_key, issue_info, result_summary)
        icon = "✅ Yes" if detected else "❌ No"
        tables = ", ".join(issue_info["expected_tables"])
        lines.append(f"| {issue_info['description']} | `{tables}` | {icon} |")

    lines.append("")
    detected_count = sum(
        1 for k, v in planted_issues.items()
        if _check_planted_issue(k, v, result_summary)
    )
    lines.append(
        f"**Planted issue detection rate**: {detected_count}/{len(planted_issues)} "
        f"({100 * detected_count // len(planted_issues)}%)"
    )
    lines.append("")

    return "\n".join(lines)


def _check_planted_issue(issue_key, issue_info, result_summary):
    """Check if a planted issue was detected by the pipeline."""
    findings = result_summary["findings"]
    pii = result_summary["pii_inventory"]
    relations = result_summary["relationships"]

    if issue_key == "no-primary-key":
        return any(
            f["rule"] == "no-primary-key" and f["table"] in issue_info["expected_tables"]
            for f in findings
        )

    if issue_key == "plaintext-secret":
        return any(
            f["rule"] == "plaintext-secret" and f["table"] in issue_info["expected_tables"]
            for f in findings
        )

    if issue_key == "duplicate-index":
        return any(
            f["rule"] == "duplicate-index" and f["table"] in issue_info["expected_tables"]
            for f in findings
        )

    if issue_key.startswith("implied-fk:"):
        _, ref = issue_key.split(":", 1)
        table, col = ref.split(".")
        return any(
            r["kind"] == "implied"
            and r["from_table"] == table
            and col in r["from_columns"]
            for r in relations
        )

    if issue_key == "orphan-table":
        return any(
            t in result_summary["orphan_tables"]
            for t in issue_info["expected_tables"]
        )

    if issue_key.startswith("pii:"):
        _, ref = issue_key.split(":", 1)
        table, col = ref.split(".")
        return any(
            p["table"] == table and p["column"] == col
            for p in pii
        )

    if issue_key == "junction-table":
        return any(
            t in result_summary["junction_tables"]
            for t in issue_info["expected_tables"]
        )

    if issue_key.startswith("no-timestamps:"):
        table = issue_key.split(":", 1)[1]
        return any(
            f["rule"] == "no-timestamps" and f["table"] == table
            for f in findings
        )

    if issue_key.startswith("nullable-fk:"):
        _, ref = issue_key.split(":", 1)
        table, col = ref.split(".")
        return any(
            f["rule"] == "nullable-fk" and f["table"] == table and col in f.get("columns", [])
            for f in findings
        )

    return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    logger.info("=" * 70)
    logger.info("DUMMY DATA TEST WITH LLM CROSS-VERIFICATION")
    logger.info("=" * 70)

    # Step 1: Backup
    logger.info("\n📦 Step 1: Backing up existing output files...")
    backup_output()

    try:
        # Step 2: Run pipeline
        logger.info("\n🔬 Step 2: Running pipeline with dummy Healthcare schema...")
        result = run_pipeline()

        # Step 3: Build summary
        logger.info("\n📋 Step 3: Building result summary...")
        result_summary = build_result_summary(result)

        # Quick self-check: planted issues detection
        logger.info("\n🎯 Step 3b: Self-checking planted issue detection...")
        detected = 0
        for key, info in PLANTED_ISSUES.items():
            found = _check_planted_issue(key, info, result_summary)
            status = "✅" if found else "❌"
            logger.info(f"  {status} {info['description']}")
            if found:
                detected += 1
        logger.info(f"  Planted detection: {detected}/{len(PLANTED_ISSUES)}")

        # Step 4: LLM verification
        logger.info("\n🤖 Step 4: Calling verifier LLM...")
        ddl_text = DUMMY_DDL.read_text(encoding="utf-8")
        verification = call_verifier_llm(ddl_text, result_summary)

        if verification:
            # Step 5: Generate report
            logger.info("\n📝 Step 5: Generating verification report...")
            report = generate_verification_report(
                verification, result_summary, PLANTED_ISSUES
            )
            report_path = OUTPUT_DIR / "verification_report.md"
            report_path.write_text(report, encoding="utf-8")
            logger.info(f"  Written to {report_path}")

            # Print key metrics
            score = verification.get("accuracy_score", 0)
            correct = sum(
                1 for f in verification.get("verified_findings", [])
                if f.get("verdict") == "CORRECT"
            )
            total = len(verification.get("verified_findings", []))
            missed = len(verification.get("missed_issues", []))

            logger.info("\n" + "=" * 70)
            logger.info("RESULTS SUMMARY")
            logger.info("=" * 70)
            logger.info(f"  LLM Accuracy Score : {score}%")
            logger.info(f"  Findings Verified  : {correct}/{total} correct")
            logger.info(f"  Missed Issues      : {missed}")
            logger.info(f"  Planted Detection  : {detected}/{len(PLANTED_ISSUES)}")
            logger.info(f"  Report             : {report_path}")
        else:
            logger.warning(
                "\n⚠️  LLM verification could not run (no API key or package). "
                "Self-check results above show planted issue detection."
            )
            # Generate a partial report without LLM verification
            partial_report = _generate_partial_report(result_summary, PLANTED_ISSUES)
            report_path = OUTPUT_DIR / "verification_report.md"
            report_path.write_text(partial_report, encoding="utf-8")
            logger.info(f"  Partial report written to {report_path}")

    finally:
        # Step 6: Restore
        logger.info("\n📦 Step 6: Restoring original output files...")
        restore_output()

    logger.info("\n✅ Done!")
    return 0


def _generate_partial_report(result_summary, planted_issues):
    """Generate a report when LLM verification is unavailable."""
    lines = []
    lines.append("# 🔍 Dummy Data Self-Check Report")
    lines.append("")
    lines.append(f"**Generated**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"**Schema**: Healthcare Management System (dummy)")
    lines.append(f"**Tables analysed**: {result_summary['table_count']}")
    lines.append(f"**Total findings**: {result_summary['finding_count']}")
    lines.append("")
    lines.append("> [!NOTE]")
    lines.append("> LLM cross-verification was not available. This report shows only")
    lines.append("> the self-check against planted issues.")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 🎯 Planted Issues Detection")
    lines.append("")
    lines.append("| Planted Issue | Expected Table | Detected? |")
    lines.append("|---------------|----------------|-----------|")

    detected_count = 0
    for issue_key, issue_info in planted_issues.items():
        detected = _check_planted_issue(issue_key, issue_info, result_summary)
        if detected:
            detected_count += 1
        icon = "✅ Yes" if detected else "❌ No"
        tables = ", ".join(issue_info["expected_tables"])
        lines.append(f"| {issue_info['description']} | `{tables}` | {icon} |")

    lines.append("")
    lines.append(
        f"**Detection rate**: {detected_count}/{len(planted_issues)} "
        f"({100 * detected_count // len(planted_issues)}%)"
    )
    lines.append("")

    # Also list all findings for reference
    lines.append("---")
    lines.append("")
    lines.append("## 📋 All Pipeline Findings")
    lines.append("")
    lines.append("| Rule | Table | Severity | Message |")
    lines.append("|------|-------|----------|---------|")
    for f in result_summary["findings"]:
        msg = f["message"].replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{f['rule']}` | `{f['table']}` | {f['severity']} | {msg} |")
    lines.append("")

    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
