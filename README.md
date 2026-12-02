# CaseLoop

An AI agent that keeps up as applications change.

CaseLoop is a cloud service where an AI agent does the first pass of a KYC-style application review. A reviewer uploads an application and its PDFs. The agent checks them against a fixed checklist and reports missing documents, missing fields and conflicting information, with the document and page for each finding. When a corrected document arrives, the case is reviewed again and the timeline shows which issues are resolved and which remain open.

A human reviewer approves every follow-up task. The system never decides who gets an account. All data is synthetic.

## Status

Working:

- PostgreSQL schema (13 tables), the `account_v1` checklist, local and GCS storage
- Case creation and uploads, PDF text extraction, deterministic checks
- 8 MCP tools scoped by a signed per-attempt token (the agent has no approve tool)
- The bounded agent loop with two models: a rule-based `FakeModel` and `GeminiModel`
- Publish with the version check, issue resolution and idempotent approvals
- REST API with reviewer logins, and a Streamlit UI
- Synthetic data: the Boulder → Denver demo and a 10-sequence dev evaluation set
- Outbox relay and RabbitMQ workers: manual ack after commit, 2 retries with backoff, then a dead-letter queue and "needs human"; structured JSON logs

Next: failure-injection tests, the held-out evaluation set, GCP deployment.

## Stack

Streamlit, FastAPI, MCP (Python SDK), Gemini Flash, pypdf, PostgreSQL, RabbitMQ, Google Cloud Storage, Docker Compose on a Google Compute Engine VM.

## Setup

Needs Python 3.12, [uv](https://docs.astral.sh/uv/) and Docker.

```bash
cp .env.example .env                    # then fill in the values
uv sync
docker compose up -d                    # PostgreSQL and RabbitMQ
uv run alembic upgrade head
uv run python scripts/seed_reviewer.py "Your Name"   # prints a login token (shown once)
```

## Running locally

Four processes, each in its own terminal (PostgreSQL and RabbitMQ from `docker compose up -d postgres rabbitmq`):

```bash
uv run uvicorn caseloop.apps.api.main:app --reload       # API on :8000, MCP tools at /mcp
uv run python -m caseloop.apps.relay.main                # outbox -> RabbitMQ
uv run python -m caseloop.apps.worker.main               # reviews jobs (start after the API)
uv run streamlit run src/caseloop/apps/ui/app.py         # UI; paste the token in the sidebar
```

In the UI, create a case from `data/demo/boulder_denver/` (form fields in `case.json`, PDFs in `docs/`). The review starts automatically: the upload writes an outbox row, the relay queues it, a worker reviews it, and the page refreshes itself until the result is there. A corrected upload is reviewed the same way.

### Model

`MODEL_BACKEND` in `.env` selects the model:

- `fake`: deterministic and rule-based, no API key and no cost. It is also the evaluation baseline.
- `gemini`: needs `GEMINI_API_KEY` and `GEMINI_MODEL` (an exact model ID). `GEMINI_TEMPERATURE` empty means the model's default.

Spending is capped per process by `MAX_MODEL_CALLS_PER_RUN` and `MAX_MODEL_TOKENS_PER_RUN`; past either, model calls fail instead of spending more. 429 and 5xx errors are retried with backoff.

Each review writes `replay/<attempt_id>.jsonl`: every tool call with its arguments and result, and a summary. Secret values are redacted. Set `REPLAY_DIR=off` to disable.

### Reviewer web app (React + TypeScript)

```bash
cd web && npm install && npm run dev      # http://localhost:5173 (needs the API on :8000)
npm test                                  # Vitest unit and component tests
npm run gen:api                           # regenerate API types after changing the API
```

Accounts are created by an administrator: `uv run python scripts/seed_reviewer.py "Name" --email you@example.com` (asks for a password); reset one with `scripts/set_password.py <email>`. In Docker the app is served on http://localhost:8080. The Streamlit UI (:8501) remains as a backup.

### With Docker Compose (the full system)

```bash
docker compose up -d --build                 # postgres, rabbitmq, migrate, api, ui, relay, worker
docker compose up -d --scale worker=4        # more workers
docker compose logs -f worker relay          # JSON logs, one line per event
```

Web app on http://localhost:8080, API on http://localhost:8000, Streamlit backup UI on http://localhost:8501, RabbitMQ management on http://localhost:15672. An upload writes an outbox row in the same transaction; the relay publishes it, and a worker reviews it and acknowledges the message only after the result is committed. Failed reviews are retried after 5 s and 30 s; the third failure goes to `review_jobs.dlq` and the case is marked "needs human".

## Evaluation

```bash
uv run python scripts/gen_cases.py eval                                   # data/eval/dev/ (10 sequences)
uv run python experiments/accuracy/score.py --split dev --model fake      # baseline
uv run python experiments/accuracy/score.py --split dev --model gemini    # uses the API key
uv run python experiments/accuracy/score.py --split dev --repeats 3       # mean and spread
uv run python experiments/accuracy/score.py --rescore experiments/results/raw/<file>.json
```

Each sequence is an original submission plus an update, with an answer key that the generator checks against its own PDFs. The scorer uses a separate `caseloop_eval` database that it recreates on every run. It reports issue-level precision and recall on the agent-judged checks, false positives on clean cases, whether open and resolved issues match the key, and whether evidence cites the expected document. Results go to `experiments/results/` with the model ID, temperature, prompt hash and git commit.

A dev run with Gemini makes roughly 200 model calls, so raise `MAX_MODEL_CALLS_PER_RUN` first.

**Stress set (Phase 5b).** `scripts/gen_cases.py stress` writes 228 sequences to `data/eval/stress/` in four chunks (`new`, `injection`, `heldout_layouts`, `seen`): 8 mistake types × 4 update types × 3 layout groups × 2, plus a 36-sequence hidden-instruction suite. Three layouts (Ridgeline Bank, Aspenglow Power & Gas, a card-style ID) appear only here. Run each chunk with `--split stress/<chunk>`, then combine the raw files with `--rescore a.json b.json …`. The report adds accuracy by mistake type, update type and layout (seen vs unseen), the injection suite's "fooled" and "exactly right" rates, 95% confidence intervals, and a per-sequence CSV. `--model replay` replays each answer key through the real tools as a free pipeline check; it should score 100%.

## Tests

```bash
uv run pytest tests/unit            # no services needed
uv run pytest                       # also integration tests; needs PostgreSQL from docker compose
```

Integration tests use a separate `caseloop_test` database and roll back after each test. No test calls the real Gemini API.

## Limitations

- One fictional account-application checklist
- English text-based PDFs only (no OCR)
- Synthetic records only
