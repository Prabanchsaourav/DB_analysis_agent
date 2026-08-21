"""The interpretation stage - the only file in this project that calls an API.

Everything before this stage states facts. This stage reads those facts and
works out what they mean: which tables form a business area, what each table is
probably for, what the risks are in business terms, and what we still need to
ask the client.

Ground rules, because the output goes in front of a client:

* The model never touches the database. It sees the compact projection built by
  schema_projection.py - names, types, keys, links, comments - and nothing else.
  No credentials, no business records.
* Every answer comes back as structured data against a fixed schema, so the
  report is assembled by our code rather than by parsing prose.
* Token count and cost are checked before every request, and the run refuses
  rather than overspending.
* narrative_guard.py checks the result afterwards. Nothing here is trusted.

Large schemas are handled by splitting: each chunk is interpreted on its own,
then a final pass merges the chunk results into one view of the system.
"""

import json
import logging
import os
from datetime import datetime
from pathlib import Path

from audit import log_audit
from schema_projection import (
    chunk_tables,
    project_schema,
    projection_summary,
    render_projection,
    subset,
)

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logger = logging.getLogger("llm-analyst")

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "./output"))
NARRATIVE_FILE = OUTPUT_DIR / "narrative.json"

DEFAULT_MODEL = "claude-opus-5"
DEFAULT_MAX_INPUT_TOKENS = 200_000

# Published rates, per million tokens. Only used to report what a run cost.
PRICING = {
    "claude-opus-5": (5.00, 25.00),
    "claude-sonnet-5": (3.00, 15.00),
    "claude-haiku-4-5": (1.00, 5.00),
}

CONFIDENCE = {"type": "string", "enum": ["high", "medium", "low"]}
STRING_LIST = {"type": "array", "items": {"type": "string"}}


def _domain_schema():
    return {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "description": {"type": "string"},
            "tables": STRING_LIST,
            "confidence": CONFIDENCE,
        },
        "required": ["name", "description", "tables", "confidence"],
        "additionalProperties": False,
    }


CHUNK_SCHEMA = {
    "type": "object",
    "properties": {
        "domains": {"type": "array", "items": _domain_schema()},
        "tables": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "table": {"type": "string"},
                    "purpose": {"type": "string"},
                    "confidence": CONFIDENCE,
                },
                "required": ["table", "purpose", "confidence"],
                "additionalProperties": False,
            },
        },
        "unknowns": STRING_LIST,
        "open_questions": STRING_LIST,
    },
    "required": ["domains", "tables", "unknowns", "open_questions"],
    "additionalProperties": False,
}

SYNTHESIS_SCHEMA = {
    "type": "object",
    "properties": {
        "system_summary": {"type": "string"},
        "domains": {"type": "array", "items": _domain_schema()},
        "risks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "business_impact": {"type": "string"},
                    "evidence": {"type": "string"},
                    "severity": CONFIDENCE,
                    "tables": STRING_LIST,
                },
                "required": ["title", "business_impact", "evidence", "severity", "tables"],
                "additionalProperties": False,
            },
        },
        "unknowns": STRING_LIST,
        "open_questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "why": {"type": "string"},
                },
                "required": ["question", "why"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["system_summary", "domains", "risks", "unknowns", "open_questions"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """You are reverse-engineering a database for a consultancy that has just taken \
over a client's system. The engineers who built it are gone; there is no documentation and no \
handover. This description is what the incoming team will rely on.

You are given only the structure of the database - table and column names, types, keys, \
relationships, any comments the original developers left, and approximate row counts. You cannot \
see a single row of data.

How to work:

- Use only what is in the facts given to you. Never mention a table or column that does not \
appear there. If you need something you were not given, say so instead of assuming it.
- Infer purpose from names, types, keys and how tables connect. A table joining two others is \
usually a relationship; a table nothing points at may be unused, imported or standalone.
- Be explicit about confidence. A well-named table with a comment is high confidence. A table \
called something opaque is low confidence - say plainly that its purpose is unclear rather than \
inventing one. Marking things unclear is more useful here than sounding certain.
- Write for a business analyst, not an engineer. No SQL, no jargon, no column types in prose. \
Say what a thing is for and what it would mean to the business if it were wrong.
- Row counts are approximate estimates from the database, not exact. Treat a count of zero as a \
strong hint that something is unused, but never as proof.
- When something matters and you genuinely cannot determine it from structure alone, turn it into \
a question for the client. These questions are one of the most valuable parts of your output."""


class LLMUnavailable(RuntimeError):
    """Raised when the interpretation stage cannot run - no key, no package, over budget."""


def _client():
    try:
        import anthropic
    except ImportError:
        raise LLMUnavailable(
            "The 'anthropic' package is not installed. Run: pip install -r requirements.txt"
        )

    if not (os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")):
        raise LLMUnavailable(
            "No Anthropic credentials found. Set ANTHROPIC_API_KEY in .env, or run 'ant auth login'."
        )

    return anthropic.Anthropic()


def _model():
    return os.getenv("LLM_MODEL", DEFAULT_MODEL)


def _cost(usage):
    """What this call cost, in dollars, from the published per-million rates."""
    input_rate, output_rate = PRICING.get(_model(), PRICING[DEFAULT_MODEL])
    cached = getattr(usage, "cache_read_input_tokens", 0) or 0
    written = getattr(usage, "cache_creation_input_tokens", 0) or 0
    return (
        usage.input_tokens * input_rate
        + cached * input_rate * 0.1        # cached reads are about a tenth
        + written * input_rate * 1.25      # writing to the cache carries a premium
        + usage.output_tokens * output_rate
    ) / 1_000_000


def _preflight(client, system, prompt, label):
    """Refuse to send anything larger than the configured ceiling."""
    ceiling = int(os.getenv("LLM_MAX_INPUT_TOKENS", DEFAULT_MAX_INPUT_TOKENS))
    counted = client.messages.count_tokens(
        model=_model(),
        system=system,
        messages=[{"role": "user", "content": prompt}],
    ).input_tokens

    logger.info(f"{label}: {counted:,} input tokens (ceiling {ceiling:,})")
    if counted > ceiling:
        raise LLMUnavailable(
            f"{label} needs {counted:,} input tokens, over the LLM_MAX_INPUT_TOKENS ceiling of "
            f"{ceiling:,}. Lower LLM_CHUNK_TABLE_COUNT to split the schema further, or raise the "
            "ceiling deliberately."
        )
    return counted


def _ask(client, prompt, schema, label, effort="high", max_tokens=16000):
    """One structured request. Returns (parsed dict, usage)."""
    system = [{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}]
    _preflight(client, system, prompt, label)

    response = client.messages.create(
        model=_model(),
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        output_config={
            "effort": effort,
            "format": {"type": "json_schema", "schema": schema},
        },
    )

    if response.stop_reason == "refusal":
        raise LLMUnavailable(f"{label}: the request was declined by the model's safety system.")

    text = next(block.text for block in response.content if block.type == "text")
    logger.info(
        f"{label}: {response.usage.output_tokens:,} output tokens, "
        f"{getattr(response.usage, 'cache_read_input_tokens', 0) or 0:,} read from cache, "
        f"${_cost(response.usage):.4f}"
    )
    return json.loads(text), response.usage


def _chunk_prompt(projection):
    parts = [
        "Here is the structure of part of a client database.",
        "",
        render_projection(projection),
    ]
    if projection.get("external_relationships"):
        parts += [
            "",
            "These tables also link to tables outside this excerpt (shown for context only - do "
            "not describe those tables):",
            *(f"  {r}" for r in projection["external_relationships"]),
        ]
    parts += [
        "",
        "Group these tables into business areas, and give each table a one-sentence plain-English "
        "purpose. List anything you could not determine, and any questions worth asking the client.",
    ]
    return "\n".join(parts)


def _synthesis_prompt(chunk_results, projection, findings):
    parts = [
        "You previously analysed a client database in parts. Here are the results of each part.",
        "",
        json.dumps(chunk_results, indent=1),
        "",
        "Structural facts about the database as a whole:",
        f"  tables: {projection['table_count']}",
        f"  relationships enforced by the database: "
        f"{len(projection['relationships']) - projection['signals']['unenforced_links']}",
        f"  relationships implied by naming but NOT enforced: "
        f"{projection['signals']['unenforced_links']}",
    ]
    for label, key in [
        ("tables with no relationships at all", "orphan_tables"),
        ("many-to-many join tables", "junction_tables"),
        ("most connected tables", "hubs"),
    ]:
        if projection["signals"][key]:
            parts.append(f"  {label}: {', '.join(projection['signals'][key])}")
    if projection["signals"]["cycles"]:
        parts.append(
            "  circular references: "
            + "; ".join(" -> ".join(c) for c in projection["signals"]["cycles"])
        )

    empty = [t["name"] for t in projection["tables"] if t["rows"] == 0]
    if empty:
        parts.append(f"  tables with an estimated zero rows: {', '.join(empty)}")

    if findings:
        parts += [
            "",
            "Technical problems found by the automated rule checks:",
            *(
                f"  [{f['severity']}] {f['rule']} on {f['table']}: {f['message']}"
                for f in findings["findings"][:60]
            ),
        ]

    parts += [
        "",
        "Now produce the handover description for the whole system:",
        "- a summary of what this system appears to be and what it does, in a few short paragraphs;",
        "- the final set of business areas, merging duplicates across the parts;",
        "- the risks, written as business consequences rather than technical faults, each with the "
        "evidence it rests on;",
        "- what could not be determined from structure alone;",
        "- the questions to put to the client, each with why it matters.",
    ]
    return "\n".join(parts)


def analyse(schema, relations, findings=None):
    """Runs the interpretation stage and writes narrative.json."""
    client = _client()

    projection = project_schema(schema, relations)
    stats = projection_summary(projection)
    logger.info(
        f"Projected {stats['tables']} tables to ~{stats['approx_tokens']:,} tokens "
        f"({stats['characters']:,} characters)"
    )

    chunks = chunk_tables(projection, relations)
    logger.info(f"Interpreting in {len(chunks)} chunk(s) of up to {max(len(c) for c in chunks)} tables")

    total_cost, total_input, total_output = 0.0, 0, 0
    chunk_results = []

    for index, table_names in enumerate(chunks, start=1):
        piece = subset(projection, table_names) if len(chunks) > 1 else projection
        result, usage = _ask(
            client,
            _chunk_prompt(piece),
            CHUNK_SCHEMA,
            label=f"chunk {index}/{len(chunks)}",
            effort="medium" if len(chunks) > 1 else "high",
        )
        chunk_results.append(result)
        total_cost += _cost(usage)
        total_input += usage.input_tokens
        total_output += usage.output_tokens

    synthesis, usage = _ask(
        client,
        _synthesis_prompt(chunk_results, projection, findings),
        SYNTHESIS_SCHEMA,
        label="synthesis",
        effort="high",
        max_tokens=32000,
    )
    total_cost += _cost(usage)
    total_input += usage.input_tokens
    total_output += usage.output_tokens

    glossary = {}
    for result in chunk_results:
        for entry in result["tables"]:
            glossary[entry["table"]] = {
                "purpose": entry["purpose"],
                "confidence": entry["confidence"],
            }

    narrative = {
        "generated_at": datetime.now().isoformat(),
        "model": _model(),
        "chunks": len(chunks),
        "system_summary": synthesis["system_summary"],
        "domains": synthesis["domains"],
        "glossary": glossary,
        "risks": synthesis["risks"],
        "unknowns": synthesis["unknowns"],
        "open_questions": synthesis["open_questions"],
        "usage": {
            "input_tokens": total_input,
            "output_tokens": total_output,
            "estimated_cost_usd": round(total_cost, 4),
        },
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    NARRATIVE_FILE.write_text(json.dumps(narrative, indent=2), encoding="utf-8")

    logger.info(
        f"Interpretation complete: {len(narrative['domains'])} business area(s), "
        f"{len(glossary)} table description(s), {len(narrative['risks'])} risk(s), "
        f"${total_cost:.4f}"
    )
    log_audit("llm_analyst", "interpreted", {
        "model": _model(),
        "chunks": len(chunks),
        "domains": len(narrative["domains"]),
        "cost_usd": round(total_cost, 4),
    })
    return narrative
