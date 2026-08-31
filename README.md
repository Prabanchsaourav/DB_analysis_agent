# DB Analysis Agent

Understands a client's database when nobody is left to explain it.

You get credentials and nothing else — no documentation, no handover, and the engineer who built the system has gone. This agent connects **read-only**, reads the database's own description of itself, works out how it fits together, and produces two reports: a technical one for engineers and a plain-English one for business analysts and the client.

It is a sibling of `aisdlc-dev-orchestrator` and follows the same backend layout, but it is fully independent: its own repo, its own config, no shared runtime.

## The two reports

| | `output/report.md` | `output/business_report.html` |
| --- | --- | --- |
| For | Engineers | Business analysts, client-facing people |
| Contains | Tables, columns, types, keys, indexes, relationships, ERD, design findings | What the business does, its areas, a domain map, the entities and the lifecycles their data actually moves through, the processes that run across them, who uses it, a plain-English glossary, where the volume sits, what could not be determined, and questions for the client |
| Produced by | Rules only — fully deterministic | The same facts plus an aggregate data profile, analysed by Claude and checked against the real schema and the real data |

The HTML report is self-contained: styles inlined, diagram drawn as SVG, nothing fetched from the internet. Email it as one file, or print it to PDF from the browser.

## What it actually does

A database holds two very different things: the **data** (business rows) and the **schema** (the description of that data). Every SQL database stores its own schema inside itself, in system tables called the *catalog*. This agent reads the catalog, and — optionally — reads the data itself, but **only ever in aggregate**: counts, distinct values, distributions, ranges. It never reads, stores or sends an individual record, and a column that looks personal or secret is counted but never characterised.

From that it derives:

1. **Structure** — per table: columns, types, nullability, defaults, primary key, unique and check constraints, indexes, comments, approximate row count.
2. **Relations** — the foreign-key graph and what it implies: cardinality (`1-1`, `1-N`, `M-N`), junction tables, tables with no relationships, reference cycles, the most-connected tables, and an ERD. It also *infers* relationships nobody declared — a column named after another table's key with no foreign key behind it is a real relationship the database is not enforcing.
3. **Data profile** — read-only aggregates over the actual data: null rates, distinct counts, and for a column holding a small repeating vocabulary, the values themselves with their share of rows, plus ranges for dates and numbers. This is where a client's real vocabulary and lifecycle states come from — `orders.status` holding `pending / shipped / delivered / cancelled` is a fact read off the data, not a guess from the column name. A column whose name or sampled values look personal or secret is counted but never characterised; no individual record is ever read. Optional, on by default when there is a live database (`ENABLE_PROFILING=true`).
4. **Business analysis** — what the organisation appears to do, the tables grouped into named business areas, the entities and the lifecycles their data moves through, the processes that run across areas, who uses the system, what is still active, a glossary of the client's own terms, and the questions worth asking the client. This is a description, not a review — no rule engine can do it, and it does not rate the schema or raise risks.
5. **Design findings** *(optional, off by default)* — 14 rules over the structure, for the technical report only. Set `ENABLE_ANALYSIS=true`.

| Severity | Rules |
| --- | --- |
| HIGH | `no-primary-key`, `fk-type-mismatch`, `plaintext-secret` |
| MEDIUM | `fk-no-index`, `implied-fk`, `fk-cycle`, `pii-column` |
| LOW | `nullable-fk`, `duplicate-index`, `naming-drift`, `wide-table` |
| INFO | `no-timestamps`, `unbounded-text`, `orphan-table` |

## Read-only

Enforced at four independent levels, so no single mistake can cause a write:

1. **The database user.** A login with only `CONNECT` / `USAGE` / `SELECT`. This is the real protection — the server itself refuses. `sample/00_readonly_user.sql` creates one for the demo database.
2. **The session.** Every connection is put into read-only mode on connect.
3. **A SQL guard.** `assert_select_only()` in `src/db_connector.py` rejects anything that is not a plain read, rejects write keywords, and rejects multi-statement SQL.
4. **What the code does.** Catalog introspection only.

**Row counts** come from the database's own catalog estimates (`pg_class.reltuples`, `information_schema.TABLES.TABLE_ROWS`) — instant, and no table scan against a live system. `--exact-counts` switches to `SELECT COUNT(*)` when precision matters; every count records which method produced it.

**Partial access is reported, not hidden.** If the login cannot see a schema or a table, that is recorded in `access_notes` and printed in the report. A short report caused by missing privileges must never look like a small database.

## What goes to the model, and what does not

The business analysis stage is the only part that leaves the machine. It receives a compressed projection of the extracted structure — table and column names, types, keys, relationships, comments, constraints, view SQL — plus the aggregate data profile: null rates, distinct counts, and the value distributions and ranges described above. It never receives credentials, and never an individual record. A column classified as personal or secret is represented only by a count, never a value.

Three safeguards on the output:

- **Structured, not prose** — the model answers against a fixed schema, and our code assembles the report.
- **Verified** — `src/narrative_guard.py` checks every table and column the model named against the real schema. Anything invented is removed and recorded; the report says so.
- **Confidence is visible** — each area, table description and risk carries a confidence level, and everything inferred is tagged as such.

Cost is controlled before the request, not after: the token count is checked against `LLM_MAX_INPUT_TOKENS` and the run refuses rather than overspending. Large schemas are split into chunks along the relationship graph, so related tables stay together and chunks grow in number rather than size.

## System architecture

```
schema_extractor -> relation_mapper -> data_profiler -> [schema_analyzer]
   schema.json       relations.json     profile.json      findings.json
                                              |
                                        [ba_analyst] -> narrative.json
                                              |
                          report_builder (report.md)  +  business_report (HTML)
```

1. **Schema Extractor (`src/schema_extractor.py`)** — read-only introspection into the canonical `schema.json`.
2. **Relation Mapper (`src/relation_mapper.py`)** — the FK graph, inferred relationships, the Mermaid ERD.
3. **Data Profiler (`src/data_profiler.py`)** — reads the data in aggregate: null rates, distinct counts, value distributions, ranges. Needs a live database. Optional.
4. **Schema Analyzer (`src/schema_analyzer.py`)** — the rule engine, for the technical report. Optional.
5. **PII Classifier (`src/pii_classifier.py`)** — classifies sensitive columns, and gates what the profiler is allowed to characterise.
6. **Schema Projection (`src/schema_projection.py`)** — compresses structure and profile into the compact form the model reads, and chunks it. No API calls.
7. **BA Analyst (`src/ba_analyst.py`)** — the only file that calls an API. Three passes: orient, read each business area, synthesize.
8. **Narrative Guard (`src/narrative_guard.py`)** — verifies the model's output against the schema and the profiled data, including that every claimed lifecycle state actually occurs.
9. **Report Builder (`src/report_builder.py`)** — the technical Markdown report.
10. **Business Report (`src/business_report.py`)** — the client-facing HTML report.
11. **Analysis Agent (`src/analysis_agent.py`)** — runs the stages in order; the CLI entry point.
12. **DB Connector (`src/db_connector.py`)** — the read-only engine and SQL guard.
13. **Audit System (`src/audit.py`)** — structured log of every run, same format as the orchestrator's.
14. **Web Server (`src/server.py`)** — FastAPI backend, dashboard and `/api/*`.

## Installation

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Configuration

Copy `.env.example` to `.env`. The important ones:

```env
DB_URL=postgresql+psycopg2://analyst_ro:analyst_ro@localhost:5433/sampledb
DB_SCHEMAS=              # empty or * = every application schema this login can see
                         # (leave empty for the demo, which now has two)
EXACT_ROW_COUNTS=false
ENABLE_PROFILING=true
PROFILE_MAX_DISTINCT=25
ENABLE_LLM=true
ANTHROPIC_API_KEY=
LLM_MODEL=claude-opus-5
LLM_MAX_INPUT_TOKENS=200000
LLM_CHUNK_TABLE_COUNT=60
LLM_CONCURRENCY=4
ENABLE_ANALYSIS=false
SYSTEM_NAME=Database Review
OUTPUT_DIR=./output
PORT=8002
```

`DB_URL` is a SQLAlchemy URL, so the engine is whatever driver you install:

| Engine | URL |
| --- | --- |
| PostgreSQL | `postgresql+psycopg2://user:pass@host:5432/db` |
| MySQL / MariaDB | `mysql+pymysql://user:pass@host:3306/db` |
| SQLite | `sqlite:///./local.db` |
| SQL Server | `mssql+pyodbc://user:pass@host/db?driver=ODBC+Driver+18+for+SQL+Server` |

**Point it at a read-only user.** The agent works as a superuser, but then only layers 2–4 are protecting you.

## Usage

### 1. The demo database

A deliberately flawed Postgres schema with seed data, so everything runs with no real credentials:

```bash
docker compose up -d db
```

It is built to exercise the whole report, not just the rules: **two schemas** (`public` and `hr`, with a cross-schema foreign key), a realistic volume spread (~12,000 order items down to 2), an **empty table** (`wishlists` - the feature that was never switched on), table and column **comments**, a table with **no primary key**, a **junction** table, a **reference cycle**, an **inferred but unenforced** link, and a 45-column **leftover import**.

The init scripts only run when the data volume is empty. After changing anything in `sample/`, recreate it — this **deletes the demo data**, which is fine because it is entirely regenerated from `sample/`:

```bash
docker compose down -v && docker compose up -d db
```

Confirm the role really is read-only before trusting anything else — this must fail:

```bash
docker exec -it db-analysis-postgres psql -U analyst_ro -d sampledb -c "CREATE TABLE t (x int);"
```

### 2. Running an analysis

```bash
python3 src/analysis_agent.py --client "Acme Retail"
```

Artefacts go to `output/clients/acme-retail/`, so one engagement never overwrites another. Without `--client` they go to `output/`.

```bash
python3 src/analysis_agent.py --no-llm          # measured facts only, no API call
python3 src/analysis_agent.py --no-profile      # skip data profiling, structure only
python3 src/analysis_agent.py --analyze         # add the design rule engine
python3 src/analysis_agent.py --exact-counts    # SELECT COUNT(*) instead of estimates
python3 src/analysis_agent.py --name "Acme ERP" # heading on the business report
```

### 3. The dashboard

```bash
python3 src/server.py
```

`http://localhost:8002` — overview, tables, relationships with the ERD, and the audit trail. **Run analysis** triggers a run; **Business report** opens the client-facing page. A **Findings** tab appears when `ENABLE_ANALYSIS=true`.

Everything at once, app and database together:

```bash
docker compose up
```

### 4. Component usage

Each stage reads the previous stage's artefact and can be run alone:

```bash
python3 src/schema_extractor.py     # -> schema.json
python3 src/relation_mapper.py      # -> relations.json + erd.mmd
python3 src/data_profiler.py        # -> profile.json       (needs a live database)
python3 src/schema_analyzer.py      # -> findings.json      (optional stage)
python3 src/ba_analyst.py           # -> narrative.json     (needs an API key)
python3 src/report_builder.py       # -> report.md
python3 src/business_report.py      # -> business_report.html
```

### 5. Testing at scale

The demo database has 13 tables, which never exercises chunking. Generate a synthetic one:

```bash
python3 tools/generate_large_schema.py --tables 400 --output ./output/large
```

## API

| Method | Endpoint | Returns |
| --- | --- | --- |
| `POST` | `/api/analyze?exact_counts=&redact=&interpret=` | Runs the pipeline, returns a summary |
| `GET` | `/business` | The client-facing HTML report |
| `GET` | `/api/status` | Which artefacts exist, and the last run time |
| `GET` | `/api/schema` · `/api/relations` | The measured facts |
| `GET` | `/api/narrative` | The business analysis — 404 when `ENABLE_LLM=false` |
| `GET` | `/api/findings` | Design findings — 404 unless `ENABLE_ANALYSIS=true` |
| `GET` | `/api/report` | `report.md` as plain text |
| `GET` | `/api/audit` · `/api/logs` | Run history and the log tail |

## Project structure

- `src/` — the pipeline stages, the connector, the server.
- `src/static/` — dashboard assets.
- `sample/` — the demo database: read-only role, flawed schema, seed data, grants.
- `tools/` — the synthetic large-schema generator.
- `output/` — generated artefacts and `audit_history.json`. Gitignored, because it describes a client's system.
- `tests/` — pipeline tests over a temporary SQLite database (no Docker needed).

## Roadmap

- Drift detection: compare two environments, or a schema file against a live database.
- Performance analysis from `pg_stat_*` (index usage, unused indexes).
- Deeper data-quality checks (duplicates, orphan rows, referential drift) beyond the aggregate profile in `src/data_profiler.py` — these would need to read individual records, so they need explicit client sign-off.
- An orchestrator integration path, once we decide whether it reads the report or calls the API.
