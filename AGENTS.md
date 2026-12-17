# AGENTS.md — Manual operativo de IncidentOps

Servicio Python (gestionado con `uv`) para triaje determinista de reportes, cálculo de SLA y ciclo de vida de incidentes, con **Arquitectura Hexagonal** (ADR-003). Este archivo describe *cómo operar el repositorio*; los principios innegociables están en `.specify/memory/constitution.md`.

## Estructura

```text
src/
├── domain/            # Núcleo puro (solo stdlib): models.py, triage_rules.py, sla_calculator.py
├── application/       # ports.py (IncidentRepositoryPort) y services.py (IncidentService)
├── adapters/
│   ├── inbound/       # api/ (FastAPI: schemas.py, app.py:create_app), cli.py (Typer) y mcp_server.py (MCP stdio)
│   └── outbound/      # sqlite/postgres repos, pgvector store, langgraph_{duplicate_detector,triage_agent}.py, agent_guardrails.py, observability.py, factory.py
├── context_audit.py        # Utilidad heredada de Semana 1 (auditoría de tokens)
└── incident_repository.py  # Benchmark heredado de Semana 1 (anti-patrón N+1, solo referencia)
evals/                 # Evals MLflow 3 fuera del núcleo (ADR-006): datasets/, scorers/, run_{dedup,triage}[_security]_eval.py, run_regression.py (sin LLM, umbrales fijos), seed_corpus.py
tests/                 # test_spec_00N_*.py, test_week4_*.py y test_week5_*.py: aceptación BDD 1:1 con specs/
specs/                 # 001 (manual), 002–006 y 007-security-hardening-gates (Spec Kit: spec.md, plan.md, tasks.md)
docs/                  # ROADMAP.md, constitution.md (borrador manual), adr/ (MADR), bitacoras/, historias/, README.es.md
.specify/              # Spec Kit: memory/constitution.md (oficial), templates, scripts (py)
.opencode/             # commands/speckit.*.md y skills/{hexagonal-architecture,bdd-acceptance,adr-writer,security-auditor,qa-test-auditor}
data/sample_incidents.json
```

## Comandos

```bash
uv sync                                   # instala dependencias (incluye dev: pytest, httpx, ruff, pyright)
just check                                # todo lo que corre el CI: hygiene, format, lint, types, test y regression (usa Docker)
uv run ruff check src/                    # fronteras hexagonales (TID251/TID252) -> All checks passed!
uv run ruff check --select S src/         # seguridad estática (sin noqa) -> All checks passed!
just regression                           # PostgreSQL real en un contenedor temporal + evals sin LLM; escribe metrics.extra.json
just openapi                              # regenera docs/api/openapi.json cuando cambia la API (el PR explica el cambio)
uv run pyright                            # tipos: estricto en domain/application, básico en el resto de src/
uv run pytest -v                          # aceptación BDD de los hitos 001-007 (100 % offline)
uv run python -m src.domain.triage_rules  # demo del motor de triaje
uv run python -m src.domain.sla_calculator
uv run python -m src.adapters.inbound.cli --help   # triage | summary | create | sla | health
uv run incidentops-mcp                    # servidor MCP (stdio); stdout = JSON-RPC, logs en stderr
uv run uvicorn --factory src.adapters.inbound.api.app:create_app --reload --port 8000
docker compose up --build                 # api + db (PostgreSQL 16) -> http://localhost:8000/ready
docker compose --profile eval up -d       # db-eval (:5433) + mlflow (http://localhost:5000), ADR-006
uv run --env-file .env python -m evals.run_triage_eval [--skip-judge]   # baseline vs agente (Hito 006)
uv run --env-file .env python -m evals.run_dedup_eval  [--skip-judge]   # suite de duplicados
uv run --env-file .env python -m evals.run_triage_security_eval         # ataques a triaje (V1, sin juez); run_dedup_security_eval = V2
uv run --env-file .env python -m evals.calibrate_triage_judge [--rubric v1|v2]   # juez vs humano (κ)
```

- `DATABASE_URL`: `sqlite:///:memory:` (por defecto), `sqlite:///incidentops.db` o `postgresql://user:pass@host:5432/db`.
- `GEMINI_API_KEY`: activa `LangGraphTriageAgent` (ADR-005); sin ella el triaje usa el motor de reglas (`strategy="heuristic_fallback"`). Las pruebas la eliminan siempre (`tests/conftest.py`).
- Evals (ADR-006): `EVAL_DATABASE_URL` (BD `*_eval`, nunca la operativa), `MLFLOW_TRACKING_URI` y `GEMINI_JUDGE_MODEL` (juez `gemini:/<modelo>`, por defecto `gemini-2.5-flash`). `mlflow` está prohibido en `src/domain`, `src/application` y `src/adapters/inbound`.
- Seguridad (ADR-007): `INCIDENTOPS_API_KEY` (con valor, `/api/v1/incidents*` exige `X-API-Key`; `/health` y `/ready` son públicos), `INCIDENTOPS_MCP_READONLY` y `MLFLOW_TRACING_ENABLED`. Todo texto externo entra a un prompt solo mediante `agent_guardrails.py`.
- Salud (ADR-008): `GET /health` es liveness (no consulta la base); `GET /ready` responde 503 si la base no responde. CLI `health` y MCP `check_health` consultan la base.
- Prueba opcional contra PostgreSQL real: `POSTGRES_TEST_URL=postgresql://... uv run pytest -v -k postgres`.

## Reglas de trabajo para el agente

1. Alterna **Plan → Build**: analiza y propone en modo Plan (solo lectura); edita y ejecuta solo en Build tras aprobación.
2. Flujo SDD: ADR (skill `adr-writer`) → `/speckit.constitution` → `/speckit.specify` → `/speckit.clarify` → `/speckit.plan` → `/speckit.tasks` → `/speckit.analyze` → `/speckit.implement`.
3. Respeta las capas (skill `hexagonal-architecture`) y escribe escenarios/pruebas con la skill `bdd-acceptance`.
4. Dependencias solo con `uv add` / `uv add --dev`; nunca `pip install`.
5. Un cambio está terminado solo con `just check` en verde (incluye Ruff, Ruff `S`, pyright y los tests).
6. No reescribas ADRs aceptados; emite uno nuevo que los reemplace.
