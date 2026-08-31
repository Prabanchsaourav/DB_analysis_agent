"""The business analysis stage - the only file in this project that calls an API.

Everything before this stage gathers evidence. This stage reads it and works out what
the client's business actually is: what the organisation does, what things it keeps
track of, what states those things move through, who uses the system, and which parts
of it are still running.

It is deliberately not a review. It does not look for faults, rate the design or
raise risks. The job is to walk into an unfamiliar business and come out able to
explain it.

Three passes, because understanding a system is not a single question:

1.  **Orient** - read the whole database at once and work out what kind of business
    this is and what the major areas are. Cheap, wide, and it frames everything after.
2.  **Read each area closely** - one call per business area, with the full evidence for
    its tables: the columns, the constraints the client's own developers wrote, the
    views they saved, and the actual distribution of values in the data. This is where
    lifecycles come from - `status` holding pending/shipped/delivered/cancelled is an
    order lifecycle, and it is a fact, not a guess.
3.  **Synthesize** - merge the areas into one account of the business.

The areas in pass 2 do not depend on each other, so they are read concurrently: on a
database with eight areas that is the difference between one minute and eight. Small
areas are folded together first, because paying a whole request to describe a
three-row settings table is waste, and reasoning effort is scaled to how much there
actually is to reason about.

Ground rules, because the output goes in front of a client:

* The model never touches the database. It reads the projection built by
  schema_projection.py: structure, plus the aggregate profile from data_profiler.py.
  No individual record, no credentials.
* Aggregates only. The model can see that `status` is 26% cancelled; it cannot see
  who cancelled. Columns holding personal data were counted, never sampled.
* Every answer comes back as structured data against a fixed schema, so the report is
  assembled by our code rather than by parsing prose.
* Token count and cost are checked before every request, and the run refuses rather
  than overspending.
* narrative_guard.py checks the result afterwards. Nothing here is trusted.
"""

import json
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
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

logger = logging.getLogger("ba-analyst")

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "./output"))
NARRATIVE_FILE = OUTPUT_DIR / "narrative.json"

DEFAULT_MODEL = "claude-opus-5"
DEFAULT_MAX_INPUT_TOKENS = 200_000

# How many area reads run at once. Bounded, because a wide database would otherwise
# open one connection per area and hit rate limits instead of going faster.
DEFAULT_CONCURRENCY = 4

# An area smaller than this is folded in with other small ones rather than getting a
# request of its own.
DEFAULT_MIN_AREA_TABLES = 4

# Below this, an area is described at medium effort. There is not enough there to
# justify the premium.
SHALLOW_AREA_TABLES = 4

# Published rates, per million tokens. Only used to report what a run cost.
PRICING = {
    "claude-opus-5": (5.00, 25.00),
    "claude-sonnet-5": (3.00, 15.00),
    "claude-haiku-4-5": (1.00, 5.00),
}

CONFIDENCE = {"type": "string", "enum": ["high", "medium", "low"]}
STRING_LIST = {"type": "array", "items": {"type": "string"}}


def _obj(properties, required=None):
    return {
        "type": "object",
        "properties": properties,
        "required": required if required is not None else list(properties),
        "additionalProperties": False,
    }


def _array(item):
    return {"type": "array", "items": item}


DOMAIN_SUMMARY = _obj({
    "name": {"type": "string"},
    "description": {"type": "string"},
    "tables": STRING_LIST,
    "confidence": CONFIDENCE,
})

ORIENT_SCHEMA = _obj({
    "system_type": {"type": "string"},
    "industry": {"type": "string"},
    "working_hypothesis": {"type": "string"},
    "domains": _array(DOMAIN_SUMMARY),
})

ENTITY = _obj({
    "table": {"type": "string"},
    "represents": {"type": "string"},
    "identified_by": {"type": "string"},
    "lifecycle_column": {"type": "string"},
    "lifecycle_states": STRING_LIST,
    "lifecycle_note": {"type": "string"},
    "volume_note": {"type": "string"},
    "confidence": CONFIDENCE,
})

PROCESS = _obj({
    "name": {"type": "string"},
    "description": {"type": "string"},
    "steps": STRING_LIST,
    "tables": STRING_LIST,
    "evidence": {"type": "string"},
    "confidence": CONFIDENCE,
})

ACTOR = _obj({
    "name": {"type": "string"},
    "description": {"type": "string"},
    "evidence": {"type": "string"},
    "confidence": CONFIDENCE,
})

TERM = _obj({
    "term": {"type": "string"},
    "meaning": {"type": "string"},
    "where": {"type": "string"},
})

QUESTION = _obj({
    "question": {"type": "string"},
    "why": {"type": "string"},
})

DOMAIN_DETAIL_SCHEMA = _obj({
    "name": {"type": "string"},
    "description": {"type": "string"},
    "what_it_does": {"type": "string"},
    "entities": _array(ENTITY),
    "processes": _array(PROCESS),
    "actors": _array(ACTOR),
    "terms": _array(TERM),
    "activity_note": {"type": "string"},
    "open_questions": _array(QUESTION),
    "confidence": CONFIDENCE,
})

SYNTHESIS_SCHEMA = _obj({
    "system_summary": {"type": "string"},
    "business_model": {"type": "string"},
    "domains": _array(DOMAIN_SUMMARY),
    "processes": _array(PROCESS),
    "actors": _array(ACTOR),
    "activity": _obj({
        "summary": {"type": "string"},
        "live_areas": STRING_LIST,
        "dormant_areas": STRING_LIST,
        "period_covered": {"type": "string"},
    }),
    "terms": _array(TERM),
    "open_questions": _array(QUESTION),
})

SYSTEM_PROMPT = """You are a business analyst who has just been given access to a new \
client's database. The people who built it are gone; there is no documentation and no \
handover. Your job is to come out of this able to explain to your own team what this \
organisation does and how its system supports that.

You are describing a business, not reviewing a database. Do not rate the design, do \
not list faults, do not raise risks or recommend changes. Nobody is asking whether \
this schema is good. They are asking what it is for.

What you are given, and all you are given:

- the structure: tables, columns, types, whether a column is required, keys, defaults, \
relationships, and any comments the original developers left;
- constraints the client's own developers wrote, which are business rules stated \
outright rather than inferred;
- the SQL of any views they saved, which is their own logic in their own words;
- an aggregate profile of the real data: how much of each column is populated, how \
many distinct values it holds, and - where a column holds a small repeating \
vocabulary - those values and their share of rows, plus ranges for dates and numbers.

You cannot see a single record. The profile is aggregate only, and columns holding \
personal or secret data were counted but never sampled, so you know an email column \
exists and is 98% populated but nothing about what is in it.

How to work:

- Ground everything in what you were given. Never name a table, column or value that \
does not appear in the facts. If you need something you were not given, turn it into a \
question for the client rather than assuming it.
- The value distributions are the most valuable thing you have. A column holding a few \
repeating values is a controlled vocabulary, and it is usually a lifecycle: name the \
states exactly as the data spells them. Never invent a state that is not in the list \
you were shown, and never tidy up its spelling.
- Read the shares. A state holding 80% of rows is where things end up; one holding 1% \
is an exception path. Say which is which.
- Read the dates the same way. First and last entry tell you when an area of the \
business started and whether it is still running. A table whose last row is years old \
is a part of the business that stopped, and that is worth saying plainly.
- Infer purpose from names, keys and how tables connect, then check it against the \
data. A table joining two others is a relationship. A table nothing points at may be \
standalone, imported or finished with.
- Be explicit about confidence. A well-named table with a comment and a clear \
vocabulary is high confidence. An opaque name with no comment is low - say its purpose \
is unclear rather than inventing one. Saying "unclear" is more useful than sounding \
certain.
- Write for a business reader. No SQL, no column types in prose, no jargon. Say what a \
thing is and what it is for, in the words someone running this business would use.
- Use the client's own vocabulary. If their data says "despatched", write despatched, \
not shipped.
- Be brief. One to three sentences per field is enough - a reader needs the fact and \
why it matters, not every number that supports it. Lead with the conclusion; drop the \
number if the conclusion stands without it. Say a thing once, in whichever section \
suits it best, rather than again in every section that touches it."""


class LLMUnavailable(RuntimeError):
    """Raised when the analysis stage cannot run - no key, no package, over budget."""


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


def _ceiling():
    return int(os.getenv("LLM_MAX_INPUT_TOKENS", DEFAULT_MAX_INPUT_TOKENS))


def _count(client, system, prompt):
    return client.messages.count_tokens(
        model=_model(), system=system, messages=[{"role": "user", "content": prompt}]
    ).input_tokens


class _Spend:
    """Running total across the passes, so one report shows one cost.

    Guarded by a lock because the area reads report into it from several threads.
    """

    def __init__(self):
        self.cost = 0.0
        self.input = 0
        self.output = 0
        self.calls = 0
        self._lock = threading.Lock()

    def add(self, usage):
        with self._lock:
            self.cost += _cost(usage)
            self.input += usage.input_tokens
            self.output += usage.output_tokens
            self.calls += 1


def _ask(client, prompt, schema, label, spend, effort="high", max_tokens=16000):
    """One structured request. Returns the parsed dict."""
    system = [{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}]

    counted = _count(client, system, prompt)
    ceiling = _ceiling()
    logger.info(f"{label}: {counted:,} input tokens (ceiling {ceiling:,})")
    if counted > ceiling:
        raise LLMUnavailable(
            f"{label} needs {counted:,} input tokens, over the LLM_MAX_INPUT_TOKENS ceiling "
            f"of {ceiling:,}. Lower LLM_CHUNK_TABLE_COUNT to split the schema further, or "
            "raise the ceiling deliberately."
        )

    # Streamed, always. A long structured answer can take more than ten minutes to
    # generate, and the SDK refuses a non-streaming request that might - up front,
    # before a single token comes back.
    with client.messages.stream(
        model=_model(),
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        output_config={
            "effort": effort,
            "format": {"type": "json_schema", "schema": schema},
        },
    ) as stream:
        response = stream.get_final_message()

    if response.stop_reason == "refusal":
        raise LLMUnavailable(f"{label}: the request was declined by the model's safety system.")

    spend.add(response.usage)
    text = next(block.text for block in response.content if block.type == "text")
    logger.info(
        f"{label}: {response.usage.output_tokens:,} output tokens, "
        f"{getattr(response.usage, 'cache_read_input_tokens', 0) or 0:,} read from cache, "
        f"${_cost(response.usage):.4f}"
    )
    return json.loads(text)


# ---------------------------------------------------------------------------
# Pass 1 - orient
# ---------------------------------------------------------------------------

ORIENT_TASK = """Read this whole database and orient yourself.

Say what kind of system it is and what industry it appears to serve, give a working \
hypothesis of what this organisation does, and divide the tables into the major areas \
of the business. Every table should belong to exactly one area. Group by what the \
tables are *for*, not by how they are named - two tables that always move together in \
the business belong together even if their names look unrelated."""


def _orient(client, projection, spend):
    """What kind of business is this, and what are its major areas?"""
    prompt = f"{render_projection(projection)}\n\n{ORIENT_TASK}"
    return _ask(client, prompt, ORIENT_SCHEMA, "pass 1 (orient)", spend, effort="medium")


def _orient_in_chunks(client, projection, relations, spend):
    """For a database too large to orient in one request: orient per chunk, then merge."""
    chunks = chunk_tables(projection, relations)
    logger.info(f"Database too large to orient in one request; orienting in {len(chunks)} parts")

    merged, types, industries, hypotheses = [], [], [], []
    for index, names in enumerate(chunks, start=1):
        piece = subset(projection, names)
        prompt = f"{render_projection(piece)}\n\n{ORIENT_TASK}"
        result = _ask(client, prompt, ORIENT_SCHEMA, f"pass 1 (orient {index}/{len(chunks)})",
                      spend, effort="medium")
        merged.extend(result["domains"])
        types.append(result["system_type"])
        industries.append(result["industry"])
        hypotheses.append(result["working_hypothesis"])

    return {
        "system_type": types[0] if types else "unknown",
        "industry": industries[0] if industries else "unknown",
        "working_hypothesis": " ".join(hypotheses),
        "domains": merged,
    }


def _assign_domains(orientation, projection):
    """Clean the model's grouping: real tables only, no duplicates, nothing dropped."""
    known = {t["name"] for t in projection["tables"]}
    seen, domains = set(), []

    for domain in orientation["domains"]:
        tables = [t for t in domain["tables"] if t in known and t not in seen]
        seen.update(tables)
        if tables:
            domains.append({**domain, "tables": tables})

    # A table the model forgot still has to be described, or the report quietly omits
    # part of the client's system.
    leftover = sorted(known - seen)
    if leftover:
        logger.info(f"{len(leftover)} table(s) were not assigned to an area: {', '.join(leftover)}")
        domains.append({
            "name": "Not clearly part of any area",
            "description": "Tables that did not group with any business area.",
            "tables": leftover,
            "confidence": "low",
        })
    return domains


def _batch_small_areas(domains):
    """Fold the small areas into one, so pass 2 is a few real reads, not many trivial ones.

    Pass 1 on a small database happily returns seven areas of two tables each. Each one
    would cost a full request to say very little, and the model reasons better about a
    handful of odds and ends seen together than about each in isolation.
    """
    minimum = int(os.getenv("LLM_MIN_AREA_TABLES", DEFAULT_MIN_AREA_TABLES))
    big = [d for d in domains if len(d["tables"]) >= minimum]
    small = [d for d in domains if len(d["tables"]) < minimum]

    if len(small) < 2:
        return domains

    combined = {
        "name": "Supporting areas",
        "description": "Several smaller areas, read together: "
                       + "; ".join(f"{d['name']} ({d['description']})" for d in small),
        "tables": [t for d in small for t in d["tables"]],
        "confidence": "medium",
        "merged_from": [d["name"] for d in small],
    }
    logger.info(
        f"Folded {len(small)} small area(s) into one read: "
        + ", ".join(d["name"] for d in small)
    )
    return big + [combined]


def _effort_for(domain):
    """Full reasoning where there is something to reason about, less where there is not."""
    return "medium" if len(domain["tables"]) < SHALLOW_AREA_TABLES else "high"


# ---------------------------------------------------------------------------
# Pass 2 - read each area closely
# ---------------------------------------------------------------------------

DOMAIN_TASK = """This is the "{name}" area of the business.

Your earlier read of it was: {description}

Now describe it properly, using the data as well as the structure:

- what this area of the business does;
- each table as a business thing: what it represents, what identifies one of them, \
and - only where individual records actually move between states over time, such as \
an order's status - the states it passes through, named exactly as the data spells \
them, with which state most of them end up in. A fixed classification that a record \
does not progress through, such as a tag name or a department name, is not a \
lifecycle - leave lifecycle_states empty for those, even if the column has few \
distinct values;
- how much of it there is, and over what period;
- the processes you can see running through these tables, as ordered steps, each with \
the evidence it rests on;
- who uses this - the kinds of people or systems the tables imply, and what tells you so;
- any term the client uses that an outsider would not understand, and what it means;
- whether this area still looks active, from the dates;
- the two or three questions from this area most worth putting to the client - not \
everything you are unsure of, only what would actually change how it is understood.

Give an entity a lifecycle only when it has one. Keep each field to a sentence or two.

Describe only the tables listed above. Do not describe tables shown only as external \
context."""


def _domain_prompt(domain, piece):
    parts = [render_projection(piece)]
    if piece.get("external_relationships"):
        parts += [
            "",
            "These tables also link to tables outside this area (context only - do not "
            "describe those tables):",
            *(f"  {r}" for r in piece["external_relationships"]),
        ]
    parts += ["", DOMAIN_TASK.format(name=domain["name"], description=domain["description"])]
    return "\n".join(parts)


def _read_domain(client, domain, projection, relations, spend):
    """One business area, in as much detail as the evidence supports."""
    label = f"pass 2 ({domain['name']})"
    piece = subset(projection, domain["tables"])
    effort = _effort_for(domain)

    # A very large area still has to fit in one request; split it the same way the
    # chunker splits a whole database, and merge the parts back into one area.
    limit = int(os.getenv("LLM_CHUNK_TABLE_COUNT", 60))
    if len(domain["tables"]) <= limit:
        return _ask(client, _domain_prompt(domain, piece), DOMAIN_DETAIL_SCHEMA, label,
                    spend, effort=effort)

    logger.info(f"{domain['name']} has {len(domain['tables'])} tables; reading it in parts")
    groups = chunk_tables(piece, relations, max_tables=limit)
    merged = None
    for index, names in enumerate(groups, start=1):
        part = _ask(
            client,
            _domain_prompt(domain, subset(projection, names)),
            DOMAIN_DETAIL_SCHEMA,
            f"{label} {index}/{len(groups)}",
            spend,
            effort=effort,
        )
        if merged is None:
            merged = part
            continue
        for key in ("entities", "processes", "actors", "terms", "open_questions"):
            merged[key].extend(part[key])
    return merged


# ---------------------------------------------------------------------------
# Pass 3 - synthesize
# ---------------------------------------------------------------------------

def _synthesis_prompt(orientation, details, projection):
    signals = projection["signals"]
    parts = [
        "You have now read every area of this client's database. Here is what you found, "
        "area by area.",
        "",
        json.dumps(details, indent=1),
        "",
        "Your first impression of the system as a whole was:",
        f"  type: {orientation['system_type']}",
        f"  industry: {orientation['industry']}",
        f"  hypothesis: {orientation['working_hypothesis']}",
        "",
        "Facts about the database as a whole:",
        f"  tables: {projection['table_count']}",
        f"  relationships enforced by the database: "
        f"{len(projection['relationships']) - signals['unenforced_links']}",
        f"  relationships implied by naming but not enforced: {signals['unenforced_links']}",
    ]
    for label, key in [
        ("tables that connect to nothing else", "orphan_tables"),
        ("tables that join two others together", "junction_tables"),
        ("most connected tables", "hubs"),
    ]:
        if signals[key]:
            parts.append(f"  {label}: {', '.join(signals[key])}")

    empty = [t["name"] for t in projection["tables"] if t.get("rows") == 0]
    if empty:
        parts.append(f"  tables holding no rows at all: {', '.join(empty)}")

    if projection.get("views"):
        parts.append(f"  saved views: {', '.join(v['name'] for v in projection['views'])}")

    parts += [
        "",
        "Now write the account of this business that your team will actually read. Keep it "
        "tight - this is a briefing, not an audit trail. Say each fact once, in whichever "
        "section it fits best, rather than repeating it across the summary, the areas and "
        "the processes.",
        "",
        "- a summary of what this organisation does and what this system is for, in two or "
        "three short paragraphs;",
        "- what the business model appears to be, in a short paragraph: who it serves, what "
        "it sells or delivers, how work reaches it;",
        "- the final set of business areas, merged where the parts overlapped, each in a "
        "sentence or two plus its table list - the detail belongs in the per-area read, not "
        "restated here;",
        "- the processes that run end to end across areas, as ordered steps - these matter "
        "more than the per-area ones, because they are what the business actually does; only "
        "the ones that add something beyond a single area's own process;",
        "- who uses the system, one line each;",
        "- what is still running and what has stopped, with the period the data covers, in a "
        "short paragraph;",
        "- the client's own vocabulary, so a newcomer can read their screens;",
        "- at most eight questions for the client - across every area, pick only the ones "
        "that would most change how this business is understood, and drop the rest.",
        "",
        "Describe the business. Do not assess the database.",
    ]
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def analyse(schema, relations, profile=None):
    """Runs the three passes and writes narrative.json."""
    client = _client()

    projection = project_schema(schema, relations, profile)
    stats = projection_summary(projection)
    logger.info(
        f"Projected {stats['tables']} tables to ~{stats['approx_tokens']:,} tokens "
        f"({stats['characters']:,} characters)"
        + ("" if profile else " - structure only, no data profile")
    )

    spend = _Spend()

    # Pass 1
    if stats["approx_tokens"] < _ceiling() * 0.8:
        orientation = _orient(client, projection, spend)
    else:
        orientation = _orient_in_chunks(client, projection, relations, spend)

    domains = _batch_small_areas(_assign_domains(orientation, projection))
    logger.info(
        f"Oriented: {orientation['system_type']} in {orientation['industry']}, "
        f"{len(domains)} business area(s) to read"
    )

    # Pass 2. The areas are independent, so they are read at the same time; results
    # come back in the original order so the report is the same every run.
    workers = max(1, min(int(os.getenv("LLM_CONCURRENCY", DEFAULT_CONCURRENCY)), len(domains)))
    logger.info(f"Reading {len(domains)} area(s), {workers} at a time")
    if workers == 1:
        details = [_read_domain(client, d, projection, relations, spend) for d in domains]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            details = list(pool.map(
                lambda d: _read_domain(client, d, projection, relations, spend), domains
            ))

    # Pass 3
    synthesis = _ask(
        client,
        _synthesis_prompt(orientation, details, projection),
        SYNTHESIS_SCHEMA,
        "pass 3 (synthesis)",
        spend,
        effort="high",
        max_tokens=24000,
    )

    # The per-table descriptions live in the domain passes, which saw the most
    # evidence, so they are the ones that go in the glossary.
    glossary, entities = {}, []
    for detail in details:
        for entity in detail["entities"]:
            glossary[entity["table"]] = {
                "purpose": entity["represents"],
                "confidence": entity["confidence"],
            }
            entities.append(entity)

    narrative = {
        "generated_at": datetime.now().isoformat(),
        "model": _model(),
        "passes": spend.calls,
        "profiled": bool(profile),
        "system_type": orientation["system_type"],
        "industry": orientation["industry"],
        "system_summary": synthesis["system_summary"],
        "business_model": synthesis["business_model"],
        "domains": synthesis["domains"],
        "entities": entities,
        "processes": synthesis["processes"],
        "actors": synthesis["actors"],
        "activity": synthesis["activity"],
        "glossary": glossary,
        "terms": synthesis["terms"],
        "open_questions": synthesis["open_questions"],
        "area_detail": [
            {
                "name": d["name"],
                "what_it_does": d["what_it_does"],
                "activity_note": d["activity_note"],
                "confidence": d["confidence"],
            }
            for d in details
        ],
        "usage": {
            "input_tokens": spend.input,
            "output_tokens": spend.output,
            "estimated_cost_usd": round(spend.cost, 4),
        },
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    NARRATIVE_FILE.write_text(json.dumps(narrative, indent=2), encoding="utf-8")

    logger.info(
        f"Analysis complete in {spend.calls} call(s): {len(narrative['domains'])} business "
        f"area(s), {len(entities)} entity description(s), {len(narrative['processes'])} "
        f"process(es), {len(narrative['terms'])} term(s), ${spend.cost:.4f}"
    )
    log_audit("ba_analyst", "analysed", {
        "model": _model(),
        "passes": spend.calls,
        "profiled": bool(profile),
        "domains": len(narrative["domains"]),
        "entities": len(entities),
        "cost_usd": round(spend.cost, 4),
    })
    return narrative


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s - %(levelname)s - %(message)s")

    def _load(name):
        path = OUTPUT_DIR / f"{name}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    analyse(_load("schema"), _load("relations"), _load("profile"))
