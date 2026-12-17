# IncidentOps

Incident triage, business-hours SLA and incident lifecycle service, with a deterministic rule engine at its core and an
optional LangGraph agent on top. Python 3.12, FastAPI, PostgreSQL + pgvector, MCP.

Versión en español: [`docs/README.es.md`](docs/README.es.md).

## What it is

IncidentOps receives free-text incident reports and returns a severity, a component and a responsible team. It also registers
incidents, detects open duplicates and audits SLA compliance in business hours.

| Capability | REST | CLI |
| :--- | :--- | :--- |
| Triage | `POST /api/v1/incidents/triage` | `triage` |
| Active incidents summary | `GET /api/v1/incidents/summary` | `summary` |
| Register + duplicate detection | `POST /api/v1/incidents` | `create` |
| SLA audit | `GET /api/v1/incidents/{id}/sla` | `sla` |
| Liveness | `GET /health` | |
| Readiness (database) | `GET /ready` | `health` |

The HTTP contract is versioned in [`docs/api/openapi.json`](docs/api/openapi.json); a test fails if the app differs from it.

The same use cases are exposed to agents through an MCP server over stdio (`uv run incidentops-mcp`).

The code follows a hexagonal architecture: `src/domain` is pure standard library, `src/application` holds ports and services,
and `src/adapters` holds FastAPI, Typer, MCP, SQLite, PostgreSQL and LangGraph. Ruff enforces the boundaries.

## Why

An LLM can read messy reports better than rules, but it can also be wrong or manipulated. This project explores how to use one
without giving up control:

- **The service works without an LLM.** With no `GEMINI_API_KEY`, or when the agent fails, triage falls back to the rule engine.
- **Measure before trusting.** Golden and adversarial datasets compare the rule engine with the agent, and the LLM judge is
  calibrated against human verdicts.
- **Guardrails around the model.** Untrusted text is sanitised and delimited before the prompt, and a deterministic floor keeps
  `P0` for the most critical cases whatever the model answers.
- **Decisions are recorded** as ADRs in [`docs/adr/`](docs/adr/).

## How to run

Requires [`uv`](https://docs.astral.sh/uv/) and, for the PostgreSQL setup and `just check`, Docker and
[`just`](https://just.systems/).

```bash
uv sync
uv run python -m src.adapters.inbound.cli triage --incident-id INC-1001 --raw-text "HTTP 502 Bad Gateway on every payment"
uv run uvicorn --factory src.adapters.inbound.api.app:create_app --port 8000   # http://localhost:8000/docs
docker compose up --build                                                      # api + PostgreSQL 16
```

Configuration is read from environment variables, listed in [`.env.example`](.env.example). Without `DATABASE_URL` the service
uses in-memory SQLite. With `INCIDENTOPS_API_KEY` set, `/api/v1/incidents*` requires the `X-API-Key` header.

## How it's tested

```bash
just check   # everything CI verifies: hygiene, format, lint, types, test, regression
just test    # only the BDD acceptance tests, fully offline (coverage of domain + application >= 80 %)
```

`just regression` runs the PostgreSQL tests against a throwaway container and the deterministic evals (rule engine on the
golden set, triage without LLM on the adversarial set). It fails if any metric drops below its threshold in
[`evals/run_regression.py`](evals/run_regression.py).

CI runs the same gates through [`ci-standard`](https://github.com/jdcarranzas/ci-standard) (profile `service`), then builds
and scans the image and publishes the project metrics. No test and no CI job calls a real LLM. The evals that use the agent or the LLM judge are run by hand:

```bash
docker compose --profile eval up -d                                  # eval database + MLflow
uv run --env-file .env python -m evals.run_triage_eval --skip-judge  # deterministic metrics only
uv run --env-file .env python -m evals.run_triage_eval               # + LLM judge
```

Latest manual reports: [triage](evals/triage_report.md) and [duplicates](evals/dedup_report.md).

## Project status

Working project, built for the course *Ingeniería de Software Asistida por IA (ISIA)* and moved to a shared quality standard
(profile `service`); see [`docs/historias/`](docs/historias/).

- Course deliverables: release [`isia-entregas`](../../releases/tag/isia-entregas). Submitted commit: tag `isia-entrega`.
- Work logs, in Spanish: [`docs/bitacoras/`](docs/bitacoras/). Roadmap: [`docs/ROADMAP.md`](docs/ROADMAP.md).
- Operating manual for people and agents: [`AGENTS.md`](AGENTS.md).
