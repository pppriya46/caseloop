# Project layout

```
caseloop/
├── src/caseloop/        application code (Python)
│   ├── core/            settings, schemas, storage, queue, logs
│   ├── db/              database tables and migrations
│   ├── domain/          the rules of the system
│   │   ├── checklist/   what every application is checked for
│   │   ├── documents/   reading PDFs and scans, uploads
│   │   ├── review/      the agent's 8 tools, publishing results, retries
│   │   └── services/    create cases, upload documents, approve tasks
│   ├── agent/           the AI side: Gemini, the stand-in model, the tool-calling loop
│   └── apps/            the programs that run
│       ├── api/         REST API
│       ├── mcp/         serves the agent's tools (inside the API)
│       ├── relay/       database -> RabbitMQ
│       └── worker/      runs the reviews
├── web/                 web app (React + TypeScript)
├── tests/               unit and integration tests
├── experiments/
│   ├── accuracy/        accuracy tests
│   ├── failures/        failure tests (crashes, outages)
│   ├── load/            load tests and charts
│   └── results/         results (start with its README)
├── data/
│   ├── demo/            two example applications
│   └── eval/            test applications with answer keys
├── scripts/             make test data, create logins, check the demo
├── deploy/              settings for the stand-in model, load tests and backups
├── docs/
│   ├── design/          DESIGN.md (how it works), this file
│   ├── proposal/        project proposals
│   └── report/          diagram, performance, cost
└── secrets/             keys, never committed
```

## Who may use what

| Code in | May use | Must not use |
|---|---|---|
| `core/` | standard libraries | the rest of `caseloop` |
| `db/` | `core/` | `domain/`, `agent/`, `apps/` |
| `domain/` | `core/`, `db/` | `apps/`, and `agent/` except one helper that masks ID numbers |
| `agent/` | `core/`, an MCP client | **`db/`, `domain/`**: the agent reaches data only through its tools |
| `apps/` | everything | |

So the agent cannot approve a task or read another case: it has no code path to the database.
