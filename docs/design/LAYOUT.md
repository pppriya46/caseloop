# CaseLoop: Codebase Layout

Status: approved (v2, src/ layout), Nov 12 2026.

## Top level

Only files that tools expect at the root stay there. Everything else lives in one of nine folders. The code uses the standard Python `src/` layout, so the name `caseloop` appears once as the project folder and once as the importable package (`from caseloop.core import config`).

```
(repo root: ~/code/caseloop)
├── src/caseloop/    application code (the Python package)
├── web/             reviewer UI: React + TypeScript (Vite, Tailwind), talks only to the REST API (added Dec 1)
├── tests/           automated tests
├── data/            synthetic cases: demo and evaluation sets
├── experiments/     accuracy evaluation and load tests, plus their results
├── scripts/         developer tools: generate data, seed a reviewer, run the demo
├── deploy/          Dockerfiles and GCP VM setup
├── docs/            proposal, design, planning, final report
├── secrets/         keys (git-ignored)
│
├── README.md
├── pyproject.toml · uv.lock · .python-version
├── docker-compose.yml · alembic.ini
└── .env · .env.example · .gitignore · .dockerignore
```

## Application code: `src/caseloop/`

Grouped by role: shared basics, data, business logic, the AI agent, and the runnable apps.

```
src/caseloop/
├── core/                   shared basics, used everywhere
│   ├── config.py           settings from env / .env
│   ├── schemas.py          Pydantic schemas: API payloads, findings, queue message
│   ├── storage.py          LocalStorage + GCSStorage
│   └── log.py              structured JSON logs
│
├── db/                     database
│   ├── models.py           the 13 tables
│   ├── session.py          engine and sessions
│   └── migrations/         Alembic migrations
│
├── domain/                 business logic (no web, no queue, no AI)
│   ├── checklist/          account_v1.yaml + loader with hash check
│   ├── documents/          PDF extraction and ingest
│   ├── review/             checks, issue keys, resolution, the 8 tools, publish (D)
│   └── services/           create case (A), upload (B), approve (E), reject (F)
│
├── agent/                  the AI side
│   ├── model.py            ModelClient interface and message types
│   ├── fake.py             FakeModel (rule-based baseline), FixedLatencyFakeModel
│   ├── mcp_tools.py        MCP client that calls the tools with the attempt token
│   ├── gemini.py           GeminiModel
│   ├── loop.py             bounded tool-calling loop
│   └── prompts.py          system prompt
│
└── apps/                   runnable processes (thin; call into domain/)
    ├── api/                FastAPI REST + auth
    ├── mcp/                MCP server wrapping domain/review tools
    ├── worker/             RabbitMQ consumer → agent → publish
    ├── relay/              outbox → RabbitMQ
    └── ui/                 Streamlit (talks only to the REST API); backup until web/ replaces it
```

## Everything else

```
tests/
├── conftest.py             test DB `caseloop_test`, rollback per test
├── unit/                   pure logic: issue keys, resolution, quote matching
└── integration/            needs Postgres / RabbitMQ: schema, publish, approval, failures

data/
├── demo/                   Boulder → Denver → corrected
└── eval/
    ├── dev/                10 sequences (prompt tuning)
    └── heldout/            20 sequences (final evaluation, frozen)

experiments/
├── accuracy/score.py       precision, recall, resolution accuracy
├── load/run_load.py        100 jobs at 1, 2 and 4 workers
└── results/                tables and plots for the report

scripts/
├── gen_cases.py            generate synthetic PDFs, form JSON, answer keys
├── seed_reviewer.py        create a reviewer and print its token
└── demo.sh                 run the full demo

deploy/
├── docker/                 api, worker, relay, ui Dockerfiles
└── gcp/                    VM setup notes and scripts

docs/
├── proposal/               CaseLoop.pdf, CaseLoop_Project_Proposal.pdf, Project Proposal.docx
├── design/                 DESIGN.md, LAYOUT.md
├── planning/               PLAN.md, RULES.md (git-ignored)
└── report/                 final report (P8)
```

## Moves needed from today's layout

| Now | Moves to |
|---|---|
| `DESIGN.md`, `LAYOUT.md` | `docs/design/` |
| `PLAN.md`, `RULES.md` | `docs/planning/` (still git-ignored) |
| `CaseLoop.pdf`, `CaseLoop_Project_Proposal.pdf`, `Project Proposal.docx` | `docs/proposal/` |
| `caseloop/` (the code) | `src/caseloop/` |
| `caseloop/config.py` | `src/caseloop/core/config.py` |
| `alembic/` | `src/caseloop/db/migrations/` (`alembic.ini` stays at the root, pointing there) |

Follow-up changes:
- Imports updated in 4 files, and `.gitignore` gets the new paths.
- `pyproject.toml` switches to an installable package, so `caseloop` imports work from anywhere. You then run `uv sync` once.
- The 9 tests must still pass afterwards.

## Dependency rules

| Code in | May use | Must not use |
|---|---|---|
| `core/` | standard libraries only | the rest of `caseloop` |
| `db/` | `core/` | `domain/`, `agent/`, `apps/` |
| `domain/` | `core/`, `db/` | `agent/`, `apps/` |
| `agent/` | `core/`, an MCP client | **`db/`, `domain/`**: the agent reaches data only through MCP tools |
| `apps/` | everything above | each other (except `apps/ui/`, which uses only HTTP) |

This means the agent physically can't approve a task or read another case, because it has no code path to the database.

## Conventions
- `snake_case` files and folders. Tables are plural.
- Tests mirror the code: `src/caseloop/domain/review/publish.py` is tested by `tests/integration/test_publish.py`.
- Generated output (`.local_storage/`, `experiments/results/raw/`) is git-ignored. The final tables and plots in `experiments/results/` are committed for the report.
