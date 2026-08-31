"""FastAPI backend + dashboard for the DB Analysis Agent.

Same shape as the orchestrator's server: /api/* endpoints over the generated
artefacts, plus a static dashboard. The one difference is that a run here is a
plain function call rather than a PTY-attached child process - there is nothing
interactive to attach to - so POST /api/analyze just runs the pipeline.
"""

import json
import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("server")

app = FastAPI(title="DB Analysis Agent")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR = Path(__file__).parent / "static"
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "./output"))


def analysis_enabled():
    """Whether the design rule engine and data classification are part of the scope."""
    return os.getenv("ENABLE_ANALYSIS", "false").lower() == "true"


def llm_enabled():
    """Whether the plain-English interpretation stage runs."""
    return os.getenv("ENABLE_LLM", "true").lower() == "true"


def _read_json(name):
    path = OUTPUT_DIR / name
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{name} not found - run an analysis first.")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail=f"{name} is not valid JSON: {exc}")


@app.get("/api/status")
def get_status():
    """What has been generated so far, so the dashboard knows whether to prompt a run."""
    artefacts = ["schema.json", "relations.json", "report.md", "erd.mmd",
                 "business_report.html"]
    if os.getenv("ENABLE_PROFILING", "true").lower() == "true":
        artefacts.append("profile.json")
    if analysis_enabled():
        artefacts.append("findings.json")
    if llm_enabled():
        artefacts.append("narrative.json")
    present = {name: (OUTPUT_DIR / name).exists() for name in artefacts}

    last_run = None
    if present["relations.json"]:
        last_run = _read_json("relations.json").get("generated_at")

    return {
        "artefacts": present,
        "ready": all(present.values()),
        "last_run": last_run,
        "input_mode": os.getenv("INPUT_MODE", "live"),
        "analysis_enabled": analysis_enabled(),
        "llm_enabled": llm_enabled(),
        "output_dir": str(OUTPUT_DIR),
    }


@app.post("/api/analyze")
def post_analyze(exact_counts: bool = False, redact: bool = True, interpret: bool = None):
    """Runs the pipeline. Read-only against the database, by construction."""
    from analysis_agent import run

    try:
        result = run(exact_counts=exact_counts, redact=redact, interpret=interpret)
    except Exception as exc:
        logger.error(f"Analysis failed: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))

    return {
        "tables": len(result["schema"]["tables"]),
        "declared_relationships": result["relations"]["declared_count"],
        "implied_relationships": result["relations"]["implied_count"],
        "findings": result["findings"]["summary"] if result["findings"] else None,
        "interpreted": bool(result["narrative"]),
    }


@app.get("/api/schema")
def get_schema():
    return _read_json("schema.json")


@app.get("/api/relations")
def get_relations():
    return _read_json("relations.json")


@app.get("/api/findings")
def get_findings():
    if not analysis_enabled():
        raise HTTPException(
            status_code=404,
            detail="Design findings are out of scope. Set ENABLE_ANALYSIS=true to turn them on.",
        )
    return _read_json("findings.json")


@app.get("/api/narrative")
def get_narrative():
    if not llm_enabled():
        raise HTTPException(
            status_code=404,
            detail="Interpretation is switched off. Set ENABLE_LLM=true to turn it on.",
        )
    return _read_json("narrative.json")


@app.get("/business")
def get_business_report():
    """The client-facing HTML report, served as its own page."""
    path = OUTPUT_DIR / "business_report.html"
    if not path.exists():
        raise HTTPException(
            status_code=404, detail="business_report.html not found - run an analysis first."
        )
    return FileResponse(path)


@app.get("/api/report", response_class=PlainTextResponse)
def get_report():
    path = OUTPUT_DIR / "report.md"
    if not path.exists():
        raise HTTPException(status_code=404, detail="report.md not found - run an analysis first.")
    return PlainTextResponse(path.read_text(encoding="utf-8"))


@app.get("/api/audit")
def get_audit():
    """Returns the audit history from the JSON file."""
    path = OUTPUT_DIR / "audit_history.json"
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []


@app.get("/api/logs", response_class=PlainTextResponse)
def get_logs():
    """Returns the last 200 lines of the agent log."""
    path = OUTPUT_DIR / "agent.log"
    if not path.exists():
        return PlainTextResponse("No logs found yet.")
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        return PlainTextResponse("".join(lines[-200:]))
    except Exception as exc:
        return PlainTextResponse(f"Error reading logs: {exc}")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def read_index():
    return FileResponse(STATIC_DIR / "index.html")


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", 8002))
    # Bind to all interfaces inside a container; to localhost only when run
    # directly on a workstation, so the reports are not served to the network.
    host = "0.0.0.0" if os.path.exists("/.dockerenv") else "127.0.0.1"
    logger.info(f"Starting server on http://{host}:{port}")
    uvicorn.run(app, host=host, port=port)
