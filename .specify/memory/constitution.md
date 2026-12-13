<!--
Sync Impact Report
- Version change: 1.3.0 → 1.4.0 (MINOR: principio VIII añadido y principios I, V y VII ampliados por ADR-007)
- Modified principles:
  I. Núcleo de dominio puro: tampoco contiene lógica de prompts ni guardrails
  V. Verificación determinista y simplicidad: añade `ruff --select S` y cobertura ≥ 80 % como compuertas de CI
  VII. Evaluación sistemática: las suites adversariales de seguridad pueden ser 100 % deterministas, sin juez LLM
- Added sections: VIII. Seguridad en los adaptadores y mínimo privilegio (ADR-007)
- Removed sections: none
- Restricciones Técnicas: `mlflow` también se admite, opt-in, en la trazabilidad de `src/adapters/outbound/`
  (refleja el código vigente; ADR-006 solo lo prohíbe en dominio, aplicación y adaptadores primarios)
- Templates requiring updates: ✅ ninguno (plan-template.md lee los principios en tiempo de ejecución)
- Follow-up TODOs: none
- History: 1.0.0 (2026-11-23) formalizada desde docs/constitution.md + ADR-003 con /speckit.constitution;
  1.1.0 (2026-11-23) incorpora ADR-004 antes de especificar la Feature 004;
  1.2.0 (2026-11-29) incorpora ADR-005 antes de especificar el Hito 005 (triaje agéntico);
  1.3.0 (2026-12-06) incorpora ADR-006 antes de especificar el Hito 006 (evaluación de agentes);
  1.4.0 (2026-12-13) incorpora ADR-007 antes de especificar el Hito 007 (endurecimiento de seguridad).
- Bump rationale: se añade un principio y se amplían otros sin eliminar ni redefinir ninguno ⇒ MINOR.
-->

# IncidentOps Constitution

## Core Principles

### I. Núcleo de dominio puro, determinista y fallback de triaje

Las reglas de negocio viven solo en `src/domain/` (`models.py`, `triage_rules.py`, `sla_calculator.py`) y ninguna
otra capa las reimplementa. El dominio permanece **100 % puro y determinista**: solo stdlib, sin SDKs de LLM,
LangGraph, LangChain, MCP ni almacenes vectoriales, y sin lógica de prompts, inyección o guardrails (ADR-007).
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

### II. Arquitectura Hexagonal estricta (ADR-003, ADR-005, ADR-006) — NO NEGOCIABLE

- `src/domain/`: sin imports de frameworks, HTTP, drivers de BD, ORMs, SDKs de LLM, orquestadores de agentes, MCP,
  librerías de evaluación (`mlflow`) ni de capas externas.
- `src/application/`: `ports.py` (puertos `typing.Protocol`: `IncidentRepositoryPort`,
  `IncidentSemanticSearchPort`, `TriageClassifierPort`, entre otros) y `services.py` (`IncidentService`); solo
  stdlib + `src.domain`. `IncidentService` clasifica únicamente a través de `TriageClassifierPort`.
- `src/adapters/inbound/`: FastAPI, Typer y el servidor MCP (stdio) delegan en `IncidentService` y obtienen sus
  dependencias solo vía `src.adapters.outbound.factory`. Toda capacidad expuesta MUST tener paridad
  REST ↔ CLI ↔ MCP.
- `src/adapters/outbound/`: implementaciones intercambiables de los puertos, seleccionadas por configuración
  (`DATABASE_URL`, credenciales del proveedor LLM).
- `mlflow` MUST NOT importarse en `src/domain/`, `src/application/` ni `src/adapters/inbound/` (ADR-006): la
  evaluación consume `src/` como cliente externo y nunca a la inversa.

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
  mediante `ruff.toml` jerárquicos en `src/domain/`, `src/application/` y `src/adapters/inbound/` (incluida la
  prohibición de `mlflow`, ADR-006): `uv run ruff check src/` debe terminar en `All checks passed!`.
- Seguridad estática: `uv run ruff check --select S src/` debe terminar en `All checks passed!`. Un hallazgo se corrige;
  MUST NOT silenciarse con `noqa` ni exclusiones sin una justificación escrita junto al código.
- CI MUST ejecutar en cada cambio el linter, el análisis `S` y las pruebas offline con cobertura ≥ 80 % de
  `src/domain/` y `src/application/`.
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

### VII. Evaluación sistemática de agentes aislada del núcleo (ADR-006)

- Todo código de evaluación (datasets *golden*, *scorers*, jueces LLM, *runners* y siembra de corpus) MUST residir en
  `evals/`, fuera de `src/`; una feature de evaluación MUST NOT modificar archivos de `src/`.
- Plataforma: MLflow 3 autohospedado (`mlflow.genai.evaluate`, `@scorer`, `make_judge`). Cada comparación MUST
  registrarse como corridas nombradas dentro de un experimento dedicado (p. ej. *baseline* determinista vs. agente).
- Las evaluaciones MUST ejecutarse contra contenedores dedicados del perfil `eval` de Docker Compose (`db-eval` +
  `mlflow`). La siembra y el reinicio de corpus MUST ocurrir solo en `db-eval` (`EVAL_DATABASE_URL` con nombre
  terminado en `_eval` y distinto de `DATABASE_URL`); la base operativa `db` nunca se altera.
- Toda evaluación de agentes MUST combinar *scorers* deterministas sobre contratos estructurados (literales del
  dominio, `strategy`, campos exactos) con LLM-as-a-Judge parametrizado por `GEMINI_JUDGE_MODEL` (URI
  `gemini:/<modelo>`, por defecto `gemini-2.5-flash`). La detección de degradación silenciosa a
  `heuristic_fallback` es obligatoria. Excepción: las suites adversariales de seguridad (ADR-007) MAY ser 100 %
  deterministas, porque su criterio es un invariante exacto y no la calidad de un texto.
- Los *scorers*, el juez y la carga de datasets MUST tener pruebas unitarias **100 % offline** en `tests/` (sin red,
  sin Docker, sin servidor MLflow ni `GEMINI_API_KEY`; el juez solo se construye, nunca se invoca).
- Los veredictos del juez LLM MUST auditarse periódicamente contra juicio humano sobre una muestra de casos antes de
  usarse para aceptar o rechazar un cambio de modelo o de *prompt*.

### VIII. Seguridad en los adaptadores y mínimo privilegio (ADR-007)

- Los guardrails de agentes MUST residir en `src/adapters/outbound/` y los controles de frontera en
  `src/adapters/inbound/`. `src/domain/` MUST NOT conocer prompts, inyección ni guardrails.
- Todo contenido externo es no confiable **aunque provenga de la base propia**. Antes de llegar a un prompt MUST
  sanearse y delimitarse con etiquetas `<untrusted_*>`; si se devuelve por MCP MUST llevar
  `untrusted_content_warning`.
- La decisión de un modelo MUST validarse de forma determinista después de recibirla. Esa validación solo puede elevar
  la protección y MUST NOT alterar reportes benignos.
- Mínimo privilegio por defecto: contenedores sin root, herramientas de escritura MCP bloqueables con
  `INCIDENTOPS_MCP_READONLY` y API protegible con `INCIDENTOPS_API_KEY`. Un valor no reconocido se interpreta como el
  modo más restrictivo.
- Las fronteras MUST limitar el tamaño de la entrada y MUST NOT devolver trazas, DSN ni mensajes internos en los
  errores.
- Cada vector mitigado MUST tener pruebas negativas offline y al menos un control benigno que siga funcionando. Las
  suites adversariales MUST ejecutarse antes (RED) y después (GREEN) de remediar, sin cambiar los casos, y MUST
  comprobar que el ataque llegó al modelo.

## Restricciones Técnicas

- Python ≥ 3.10 gestionado exclusivamente con `uv` (`uv add`, `uv sync`, `uv run`); `pyproject.toml` y `uv.lock`
  versionados.
- REST con FastAPI + Pydantic v2; CLI con Typer; servidor ASGI `uvicorn`; servidor MCP con el SDK `mcp` (stdio).
- IA (ADR-005): `langgraph` y `langchain-google-genai` (Gemini) solo en `src/adapters/outbound/`; credenciales por
  variables de entorno, nunca versionadas.
- Runtime de contenedores (ADR-004): imagen `python:3.12-slim` con `uv` y Docker Compose con servicios `api` y `db`
  (`postgres:16-alpine`).
- Evaluación (ADR-006): `mlflow` solo en `evals/` y en la trazabilidad opt-in de `src/adapters/outbound/`
  (`MLFLOW_TRACING_ENABLED`, apagada por defecto); servidor
  `ghcr.io/mlflow/mlflow:v3.18.0` con *backend* SQLite en volumen y `db-eval` (pgvector) bajo `profiles: ["eval"]`;
  `MLFLOW_TRACKING_URI`, `EVAL_DATABASE_URL` y `GEMINI_JUDGE_MODEL` por variables de entorno.

## Flujo de Desarrollo

1. Orden causal: **ADR → Constitución → `/speckit.specify` → `/speckit.clarify` → `/speckit.plan` →
   `/speckit.tasks` → `/speckit.analyze` → `/speckit.implement`**.
2. Plan (solo lectura) antes de Build; curaduría humana de `spec.md`, `plan.md` y `tasks.md` contra la verbosidad.
3. Cierre: `uv run ruff check src/`, `uv run ruff check --select S src/` y `uv run pytest -v` en verde.

## Governance

Esta Constitución prevalece sobre cualquier otro artefacto. Las enmiendas requieren un ADR (o justificación
registrada), aumento de versión semántica (MAJOR: se elimina/redefine un principio; MINOR: se añade/amplía; PATCH:
redacción) y actualización del Sync Impact Report. `/speckit.analyze` trata cualquier conflicto con un principio como
CRÍTICO.

**Version**: 1.4.0 | **Ratified**: 2026-11-23 | **Last Amended**: 2026-12-13
