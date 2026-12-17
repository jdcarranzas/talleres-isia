# IncidentOps

> Versión en español. El README principal está en inglés: [`README.md`](../README.md).

Servicio Python gestionado con [`uv`](https://docs.astral.sh/uv/) para **triaje determinista de reportes**, **SLA en horario hábil** y **ciclo de vida de incidentes** (registro, duplicados abiertos, auditoría de SLA), construido con **Arquitectura Hexagonal** y **Spec-Driven Development** (GitHub Spec Kit + OpenCode).

Curso: *Ingeniería de Software Asistida por IA (ISIA)* — Semana 2.

## Inicio rápido

```bash
uv sync
uv run ruff check src/
uv run pytest -v
uv run python -m src.adapters.inbound.cli triage --incident-id INC-1001 --raw-text "HTTP 502 Bad Gateway en todas las transacciones de la pasarela de pagos"
uv run uvicorn --factory src.adapters.inbound.api.app:create_app --port 8000   # http://localhost:8000/docs
uv run incidentops-mcp                                                           # servidor MCP (stdio)
docker compose up --build                                                        # api + PostgreSQL 16
```

| Interfaz | REST | CLI |
| :--- | :--- | :--- |
| Triaje (H001) | `POST /api/v1/incidents/triage` | `triage` |
| Resumen activos (H002) | `GET /api/v1/incidents/summary` | `summary` |
| Registro + duplicados (H003) | `POST /api/v1/incidents` | `create` |
| Auditoría SLA (H003) | `GET /api/v1/incidents/{id}/sla` | `sla` |
| Proceso vivo (ADR-008) | `GET /health` | |
| Listo, con base de datos (H004) | `GET /ready` | `health` |

## Servidor MCP

`uv run incidentops-mcp` arranca el adaptador primario MCP sobre **stdio**: el canal estándar de
salida queda reservado al protocolo JSON-RPC y los diagnósticos van al canal de error. Expone
`triage_incident`, `create_incident`, `get_active_incidents_summary`, `evaluate_incident_sla` y
`check_health`, todos delegando en `IncidentService` y seleccionando la persistencia con
`DATABASE_URL`.

Configuración del cliente MCP (la del `opencode.json` del repositorio):

```json
{
  "mcp": {
    "incidentops": {
      "type": "local",
      "enabled": true,
      "command": ["uv", "run", "--no-sync", "python", "-m", "src.adapters.inbound.mcp_server"],
      "environment": {
        "DATABASE_URL": "{env:DATABASE_URL}",
        "GEMINI_API_KEY": "{env:GEMINI_API_KEY}",
        "GEMINI_MODEL": "{env:GEMINI_MODEL}",
        "GEMINI_EMBEDDING_MODEL": "{env:GEMINI_EMBEDDING_MODEL}"
      }
    }
  }
}
```

Exporte las variables de `.env` en la shell desde la que arranca opencode; si `DATABASE_URL` llega
vacía, la persistencia cae en `sqlite:///:memory:`. En PowerShell:

```powershell
Get-Content .env | ForEach-Object {
  if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
    Set-Item -Path "Env:$($matches[1])" -Value $matches[2].Trim()
  }
}
```

## Evaluación de agentes (Hito 006, ADR-006)

La suite `evals/` compara el motor de reglas (`triage_rules_baseline`) con el agente LangGraph
(`triage_langgraph_agent`) sobre 10 casos golden. Mide `severity_exact_match`, `team_exact_match`,
`domain_contract_and_strategy` y el juez LLM `triage_rationale_quality` (`gemini:/$GEMINI_JUDGE_MODEL`).
Corre contra los contenedores del perfil `eval` y nunca toca la base operativa:

```bash
docker compose --profile eval up -d                                # db-eval :5433 + MLflow :5000
uv run --env-file .env python -m evals.run_triage_eval --skip-judge  # solo métricas deterministas
uv run --env-file .env python -m evals.run_triage_eval               # + juez LLM
uv run --env-file .env python -m evals.calibrate_triage_judge        # calibración juez vs humano (κ)
```

Los resultados quedan en el experimento `incidentops-triage-evals` de http://localhost:5000.

## Seguridad (Hito 007, ADR-007)

- **Agentes**: los reportes y el historial recuperado se sanean y se delimitan antes del prompt. Después del modelo, un
  piso determinista conserva `P0` en fugas entre organizaciones y en caídas totales de pagos manipuladas.
- **API**: con `INCIDENTOPS_API_KEY` definida, `/api/v1/incidents*` exige la cabecera `X-API-Key`; vacía, la API queda
  abierta. `GET /health` y `GET /ready` siempre son públicos.
- **Contenedor y CI**: proceso sin root (`appuser`) y `ruff check --select S src/` en cada cambio.

```bash
uv run --env-file .env python -m evals.run_triage_security_eval   # 6 casos adversariales, sin juez
```

Resultados antes/después: [`specs/007-security-hardening-gates/tasks.md`](../specs/007-security-hardening-gates/tasks.md).

## Mapa de artefactos

- Operación del repositorio: [`AGENTS.md`](../AGENTS.md) · Roadmap: [`docs/ROADMAP.md`](ROADMAP.md)
- Constitución: [`.specify/memory/constitution.md`](../.specify/memory/constitution.md) (oficial) y [`docs/constitution.md`](constitution.md) (borrador manual)
- Decisiones: [`docs/adr/`](adr/) (ADR-001 a ADR-008, MADR estricto)
- Especificaciones: [`specs/`](../specs/) · Skills: [`.opencode/skills/`](../.opencode/skills/) · Bitácoras: [`SDD_LOG.md`](bitacoras/SDD_LOG.md) y [`QA_SECURITY_LOG.md`](bitacoras/QA_SECURITY_LOG.md) (seguridad)

Los entregables del curso están en el release [`isia-entregas`](../../../releases/tag/isia-entregas); de la Semana 1 quedan en el árbol
`src/context_audit.py` y `src/incident_repository.py`.
