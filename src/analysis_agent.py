"""The agent entry point: runs the stages in order.

    schema_extractor -> relation_mapper -> data_profiler -> [schema_analyzer]
        -> [ba_analyst] -> report_builder (technical Markdown)
                         + business_report (client HTML)

Three stages are conditional:

* `data_profiler` - reads the data in aggregate, on unless ENABLE_PROFILING=false.
  It needs a live database; in DDL mode there is nothing to profile.
* `schema_analyzer` - the design rule engine, off unless ENABLE_ANALYSIS=true. It
  feeds the technical report only; the business report describes, it does not review.
* `ba_analyst` - the business analysis, on unless ENABLE_LLM=false. If it cannot run
  (no credentials, over the token ceiling, API failure) the run continues and both
  reports are produced from the measured facts alone.

Each stage writes its own artefact, so any one can be re-run alone while you are
debugging. This runner sequences them, logs to output/agent.log, and records the
run in the audit trail.

    python src/analysis_agent.py                 # full run
    python src/analysis_agent.py --no-llm        # measured facts only, no API call
    python src/analysis_agent.py --analyze       # add the design rule engine
    python src/analysis_agent.py --name "Acme"   # name on the business report
"""

import argparse
import logging
import os
import re
import sys
from pathlib import Path


def parse_args():
    parser = argparse.ArgumentParser(description="Analyse a database schema (read-only)")
    parser.add_argument("--mode", choices=["live", "ddl"],
                        help="live: introspect the database (default). ddl: parse a .sql file offline")
    parser.add_argument("--exact-counts", action="store_true",
                        help="SELECT COUNT(*) per table instead of catalog estimates (full scan)")
    parser.add_argument("--analyze", action="store_true",
                        help="Also run the design rule engine and data classification")
    parser.add_argument("--no-llm", action="store_true",
                        help="Skip the analysis stage - measured facts only, no API call")
    parser.add_argument("--no-profile", action="store_true",
                        help="Skip the data profiling stage - structure only, no data reads")
    parser.add_argument("--name", help="Client or system name shown on the business report")
    parser.add_argument("--no-redact", action="store_true",
                        help="Do not mask sensitive column names in report.md")
    parser.add_argument("--output", help="Directory for the generated artefacts")
    parser.add_argument("--client",
                        help="Client or engagement id. Artefacts go to <output>/clients/<id>, so "
                             "one engagement never overwrites another")
    return parser.parse_args()


def configure_logging(output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        handlers=[
            logging.FileHandler(output_dir / "agent.log", encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
        force=True,
    )
    return logging.getLogger("analysis-agent")


def run(mode=None, exact_counts=False, redact=None, analyze_design=None,
        interpret=None, system_name=None, do_profile=None):
    """Runs the full pipeline and returns the artefacts. Used by the CLI and the server."""
    # Imported here, after OUTPUT_DIR is settled, because each module resolves
    # its own output paths at import time.
    from audit import log_audit
    from business_report import build_business_report
    from relation_mapper import map_relations
    from report_builder import build_report
    from schema_extractor import extract

    if analyze_design is None:
        analyze_design = os.getenv("ENABLE_ANALYSIS", "false").lower() == "true"
    if interpret is None:
        interpret = os.getenv("ENABLE_LLM", "true").lower() == "true"
    if do_profile is None:
        do_profile = os.getenv("ENABLE_PROFILING", "true").lower() == "true"
    total = 4 + int(do_profile) + int(analyze_design) + int(interpret)

    logger = logging.getLogger("analysis-agent")
    log_audit("analysis_agent", "run_started", {"mode": mode or os.getenv("INPUT_MODE", "live")})

    logger.info(f"Stage 1/{total}: extracting schema")
    schema = extract(mode, exact_counts or None)

    logger.info(f"Stage 2/{total}: mapping relationships")
    relations = map_relations(schema)

    stage = 2
    profile = None
    if do_profile:
        from data_profiler import profile as run_profile

        stage += 1
        logger.info(f"Stage {stage}/{total}: profiling the data")
        try:
            profile = run_profile(schema)
        except Exception as exc:
            # Profiling is evidence, not a prerequisite. Losing it costs depth in the
            # report, not the run.
            logger.error(f"Profiling failed, continuing on structure alone: {exc}")
            log_audit("analysis_agent", "profiling_failed", {"error": str(exc)})

    findings = None
    if analyze_design:
        from schema_analyzer import analyze

        stage += 1
        logger.info(f"Stage {stage}/{total}: running the rule engine")
        findings = analyze(schema, relations)

    narrative = None
    if interpret:
        stage += 1
        logger.info(f"Stage {stage}/{total}: analysing the business")
        narrative = _analyse(schema, relations, profile, logger)

    stage += 1
    logger.info(f"Stage {stage}/{total}: building the technical report")
    build_report(schema, relations, findings, redact, include_analysis=analyze_design)

    stage += 1
    logger.info(f"Stage {stage}/{total}: building the business report")
    build_business_report(schema, relations, profile, narrative, system_name)

    log_audit("analysis_agent", "run_completed", {
        "tables": len(schema["tables"]),
        "profiled": bool(profile),
        "analysis": analyze_design,
        "interpreted": bool(narrative),
        "findings": findings["finding_count"] if findings else None,
    })

    # Keep a copy at the project root so the report is visible outside output/.
    output_dir = Path(os.getenv("OUTPUT_DIR", "./output"))
    root_report = Path(output_dir).resolve().parent / "report.md"
    source_report = output_dir / "report.md"
    if source_report.exists():
        import shutil
        shutil.copy2(source_report, root_report)
        logger.info(f"Copied report to {root_report}")

    logger.info("Done.")
    return {
        "schema": schema,
        "relations": relations,
        "profile": profile,
        "findings": findings,
        "narrative": narrative,
    }


def _analyse(schema, relations, profile, logger):
    """Runs the business analysis stage, or explains why it could not run.

    A failure here must never lose the run: the measured facts are already written,
    and both reports render without a narrative.
    """
    from audit import log_audit
    from ba_analyst import LLMUnavailable, analyse
    from narrative_guard import verify

    try:
        narrative = analyse(schema, relations, profile)
    except LLMUnavailable as exc:
        logger.error(f"Analysis skipped: {exc}")
        log_audit("analysis_agent", "analysis_skipped", {"reason": str(exc)})
        return None
    except Exception as exc:
        logger.error(f"Analysis failed: {exc}")
        log_audit("analysis_agent", "analysis_failed", {"error": str(exc)})
        return None

    checked = verify(narrative, schema, profile)

    import json
    from pathlib import Path as _Path
    _Path(os.getenv("OUTPUT_DIR", "./output"), "narrative.json").write_text(
        json.dumps(checked, indent=2), encoding="utf-8"
    )
    return checked


def main():
    args = parse_args()

    if args.output:
        os.environ["OUTPUT_DIR"] = args.output

    if args.client:
        slug = re.sub(r"[^a-z0-9]+", "-", args.client.lower()).strip("-") or "client"
        base = Path(os.environ.get("OUTPUT_DIR", "./output"))
        os.environ["OUTPUT_DIR"] = str(base / "clients" / slug)

    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    output_dir = Path(os.environ.get("OUTPUT_DIR", os.getenv("OUTPUT_DIR", "./output")))
    os.environ["OUTPUT_DIR"] = str(output_dir)
    logger = configure_logging(output_dir)

    try:
        result = run(args.mode, args.exact_counts, False if args.no_redact else None,
                     True if args.analyze else None,
                     False if args.no_llm else None,
                     args.name or args.client,
                     False if args.no_profile else None)
    except Exception as exc:
        logger.error(f"Analysis failed: {exc}")
        from audit import log_audit
        log_audit("analysis_agent", "run_failed", {"error": str(exc)})
        return 1

    print("")
    print(f"  Tables          : {len(result['schema']['tables'])}")
    print(f"  Relationships   : {result['relations']['declared_count']} declared, "
          f"{result['relations']['implied_count']} implied")
    if result["findings"]:
        summary = result["findings"]["summary"]
        print(f"  Findings        : {summary['high']} high, {summary['medium']} medium, "
              f"{summary['low']} low, {summary['info']} info")
    if result["profile"]:
        measured = result["profile"]
        print(f"  Data profile    : {measured['table_count']} tables, "
              f"{measured['queries_run']} queries, "
              f"{measured['vocabulary_columns']} column vocabularies")
    else:
        print("  Data profile    : not available (structure only)")
    if result["narrative"]:
        narrative = result["narrative"]
        verification = narrative.get("verification", {})
        print(f"  Business areas  : {len(narrative['domains'])} "
              f"({verification.get('tables_described', 0)}/"
              f"{verification.get('tables_total', 0)} tables described)")
        print(f"  Lifecycles      : {verification.get('lifecycles_verified', 0)} verified, "
              f"{len(verification.get('invented_lifecycle_states', []))} state(s) removed")
        print(f"  Analysis        : {narrative['model']}, "
              f"{narrative.get('passes', 0)} passes, "
              f"${narrative['usage']['estimated_cost_usd']:.4f}")
    else:
        print("  Analysis        : not available (measured facts only)")
    print(f"  Technical report: {output_dir / 'report.md'}")
    print(f"  Business report : {output_dir / 'business_report.html'}")
    print("")
    return 0


if __name__ == "__main__":
    sys.exit(main())
