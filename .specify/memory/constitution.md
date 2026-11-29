<!--
Sync Impact Report
- Version change: 1.1.0 → 1.2.0 (MINOR: principios I y II ampliados y principio VI añadido por ADR-005)
- Modified principles:
  I. Núcleo de dominio determinista y único → I. Núcleo de dominio puro, determinista y fallback de triaje
  II. Arquitectura Hexagonal estricta (ADR-003) → II. Arquitectura Hexagonal estricta (ADR-003, ADR-005)
- Added sections: VI. Clasificación con IA detrás de puertos con fallback determinista (ADR-005)
- Removed sections: none
- Templates requiring updates: ✅ .specify/templates/plan-template.md (Constitution Check lee los principios
  en tiempo de ejecución; sin cambios de estructura) ✅ .specify/templates/spec-template.md (sin cambios)
  ✅ .specify/templates/tasks-template.md (sin cambios)
- Follow-up TODOs: none
- History: 1.0.0 (2026-11-23) formalizada desde docs/constitution.md + ADR-003 con /speckit.constitution;
  1.1.0 (2026-11-23) incorpora ADR-004 antes de especificar la Feature 004;
  1.2.0 (2026-11-29) incorpora ADR-005 antes de especificar el Hito 005 (triaje agéntico).
- Bump rationale: el motor de reglas no se elimina ni se redefine de forma incompatible; pasa a ser baseline y
  fallback detrás de un puerto y se añade un principio nuevo. El código vigente sigue cumpliendo ⇒ MINOR.
-->

# IncidentOps Constitution

## Core Principles

### I. Núcleo de dominio puro, determinista y fallback de triaje

Las reglas de negocio viven solo en `src/domain/` (`models.py`, `triage_rules.py`, `sla_calculator.py`) y ninguna
otra capa las reimplementa. El dominio permanece **100 % puro y determinista**: solo stdlib, sin SDKs de LLM,
LangGraph, LangChain, MCP ni almacenes vectoriales.
- `classify_incident_report` (expuesto como `RuleBasedTriageClassifier`) MUST preservarse como clasificador
  baseline y fallback determinista del triaje; ningún hito puede eliminarlo ni degradarlo.
- Severidad por impacto real (síntoma × radio de afectación × métricas), nunca por urgencia percibida; `tenant_leak`
  siempre P0.
- SLA: P0 60 min y P1 240 min en reloj 24/7; P2 480 min y P3 1440 min en horario hábil L–V `[08:00, 18:00)`
  America/Bogota (ADR-002).
- Escalamiento al 75 % (`>=`) si no está `RESOLVED` ni incumplido; incumplimiento con `>`.
- Equipos: `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`. Estados: `OPEN`, `IN_PROGRESS`,
  `ESCALATION_REQUIRED`, `RESOLVED`. Este vocabulario es el único válido para cualquier clasificador.
- Clave de duplicados `<component>:<firma-del-síntoma>` calculada en el dominio.
- Mismas entradas ⇒ mismas salidas: el tiempo de referencia siempre es inyectable.

### II. Arquitectura Hexagonal estricta (ADR-003, ADR-005) — NO NEGOCIABLE

- `src/domain/`: sin imports de frameworks, HTTP, drivers de BD, ORMs, SDKs de LLM, orquestadores de agentes, MCP
  ni de capas externas.
- `src/application/`: `ports.py` (puertos `typing.Protocol`: `IncidentRepositoryPort`,
  `IncidentSemanticSearchPort`, `TriageClassifierPort`, entre otros) y `services.py` (`IncidentService`); solo
  stdlib + `src.domain`. `IncidentService` clasifica únicamente a través de `TriageClassifierPort`.
- `src/adapters/inbound/`: FastAPI, Typer y el servidor MCP (stdio) delegan en `IncidentService` y obtienen sus
  dependencias solo vía `src.adapters.outbound.factory`. Toda capacidad expuesta MUST tener paridad
  REST ↔ CLI ↔ MCP.
- `src/adapters/outbound/`: implementaciones intercambiables de los puertos, seleccionadas por configuración
  (`DATABASE_URL`, credenciales del proveedor LLM).

### III. Especificación BDD y pruebas de aceptación obligatorias

Cada hito parte de un `spec.md` con escenarios `Given / When / Then` en lenguaje de negocio, mapeados 1:1 a funciones
`test_bdd_*` en `tests/` (FastAPI `TestClient`, Typer `CliRunner` y llamadas al servidor MCP sobre almacenamiento
aislado). Un hito solo se cierra con `uv run pytest -v` al 100 %.

### IV. Persistencia sin ORM detrás de puertos (ADR-001, enmendado por ADR-004)

- SQL parametrizado escrito a mano; **prohibidos los ORMs pesados**.
- Motores soportados: SQLite (`sqlite3` estándar) para desarrollo/pruebas y PostgreSQL vía `psycopg[binary]` para
  producción, seleccionados por `DATABASE_URL` (`sqlite:///...`, por defecto `sqlite:///:memory:`;
  `postgresql://...`).
- Marcas temporales en TEXT ISO 8601 en ambos motores para paridad temporal.
- Cualquier otro motor o un ORM requiere un ADR nuevo antes de especificarse.

### V. Verificación determinista y simplicidad

- Fronteras hexagonales verificadas con Ruff (`TID251` banned-api, `TID252` `ban-relative-imports = "parents"`)
  mediante `ruff.toml` jerárquicos en `src/domain/`, `src/application/` y `src/adapters/inbound/`:
  `uv run ruff check src/` debe terminar en `All checks passed!`.
- Artefactos concisos: sin requisitos inventados fuera de esta Constitución; YAGNI.

### VI. Clasificación con IA detrás de puertos con fallback determinista (ADR-005)

- Todo clasificador con IA (p. ej. `LangGraphTriageAgent` con `StateGraph` y `ChatGoogleGenerativeAI`) MUST residir
  en `src/adapters/outbound/` e implementar `TriageClassifierPort`.
- Fallback determinista garantizado: ante error, tiempo agotado, ausencia de credenciales o una salida fuera del
  vocabulario del dominio, el adaptador MUST devolver el resultado de `RuleBasedTriageClassifier`; el triaje nunca
  falla por causa del proveedor LLM.
- Cada resultado MUST declarar su `strategy` (agente o reglas) y los `similar_incident_ids` consultados, expuestos
  por igual en REST, CLI y MCP.
- La recuperación de contexto usa solo el historial de incidentes vía `IncidentSemanticSearchPort`; sin playbooks
  ni runbooks externos.
- Pruebas automatizadas **100 % offline** con dobles de prueba para el LLM y la búsqueda semántica: ninguna prueba
  de `uv run pytest -v` requiere red, cuota ni `GEMINI_API_KEY`.

## Restricciones Técnicas

- Python ≥ 3.10 gestionado exclusivamente con `uv` (`uv add`, `uv sync`, `uv run`); `pyproject.toml` y `uv.lock`
  versionados.
- REST con FastAPI + Pydantic v2; CLI con Typer; servidor ASGI `uvicorn`; servidor MCP con el SDK `mcp` (stdio).
- IA (ADR-005): `langgraph` y `langchain-google-genai` (Gemini) solo en `src/adapters/outbound/`; credenciales por
  variables de entorno, nunca versionadas.
- Runtime de contenedores (ADR-004): imagen `python:3.12-slim` con `uv` y Docker Compose con servicios `api` y `db`
  (`postgres:16-alpine`).

## Flujo de Desarrollo

1. Orden causal: **ADR → Constitución → `/speckit.specify` → `/speckit.clarify` → `/speckit.plan` →
   `/speckit.tasks` → `/speckit.analyze` → `/speckit.implement`**.
2. Plan (solo lectura) antes de Build; curaduría humana de `spec.md`, `plan.md` y `tasks.md` contra la verbosidad.
3. Cierre: `uv run ruff check src/` + `uv run pytest -v` en verde.

## Governance

Esta Constitución prevalece sobre cualquier otro artefacto. Las enmiendas requieren un ADR (o justificación
registrada), aumento de versión semántica (MAJOR: se elimina/redefine un principio; MINOR: se añade/amplía; PATCH:
redacción) y actualización del Sync Impact Report. `/speckit.analyze` trata cualquier conflicto con un principio como
CRÍTICO.

**Version**: 1.2.0 | **Ratified**: 2026-11-23 | **Last Amended**: 2026-11-29
