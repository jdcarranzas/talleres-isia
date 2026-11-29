# Implementation Plan: Triaje agéntico con respaldo determinista

**Branch**: `005-langgraph-triage-agent` | **Date**: 2026-11-29 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/005-langgraph-triage-agent/spec.md`

## Summary

Introducir `TriageClassifierPort` en la capa de aplicación y hacer que `IncidentService` clasifique solo a través de él (`triage_incident` y `create_incident`). El dominio conserva `classify_incident_report` y añade el adaptador puro `RuleBasedTriageClassifier`. En `src/adapters/outbound/langgraph_triage_agent.py`, `LangGraphTriageAgent` orquesta un `StateGraph` (`retrieve_similar_incidents` → `reason_triage` → `fallback_rule_based` condicional) con `ChatGoogleGenerativeAI.with_structured_output`. La fábrica inyecta el agente si hay `GEMINI_API_KEY` y, si no, el clasificador por reglas. REST, CLI y MCP exponen `strategy` / `triage_strategy` y `similar_incident_ids`.

## Technical Context

**Language/Version**: Python ≥ 3.10
**Primary Dependencies**: `langgraph`, `langchain-google-genai` (ya presentes en `pyproject.toml`, aprobadas en ADR-005); sin dependencias nuevas
**Storage**: sin cambios; historial vía `IncidentSemanticSearchPort` (pgvector en PostgreSQL)
**Testing**: pytest offline con doble en memoria de `IncidentSemanticSearchPort` y LLM falso determinista
**Project Type**: web-service + CLI + servidor MCP
**Constraints**: dominio/aplicación sin `langgraph`, `langchain_*` ni `mcp` (Ruff `TID251`); cambios de contrato solo aditivos
**Scale/Scope**: 1 puerto, 1 adaptador nuevo, 2 campos de dominio, 3 adaptadores primarios actualizados

## Constitution Check

| Principio (v1.2.0) | Cumplimiento |
| :--- | :--- |
| I. Dominio puro y fallback | `TriageResult` gana 2 campos con valor por defecto; `RuleBasedTriageClassifier` (stdlib) envuelve `classify_incident_report` sin alterarlo. ✅ |
| II. Hexagonal | Puerto en `ports.py`; agente solo en outbound; inbound compone con `factory.create_incident_service`; paridad REST ↔ CLI ↔ MCP. ✅ |
| III. BDD | 5 escenarios → `tests/test_spec_005_triage_agent.py` (`test_bdd_s1`–`s5`). ✅ |
| IV. Persistencia | Sin cambios. ✅ |
| V. Verificación | `ruff check src/` + `pytest -v`. ✅ |
| VI. IA con fallback | Fallback ante falta de clave, error/timeout o salida inválida; `strategy` + `similar_incident_ids`; solo historial; pruebas offline. ✅ |

## Project Structure

### Documentation (this feature)

```text
specs/005-langgraph-triage-agent/
├── spec.md
├── plan.md
└── tasks.md
```

### Source Code (repository root)

```text
src/domain/models.py                          # TriageResult.strategy="heuristic", similar_incident_ids=(); VALID_* por get_args
src/domain/triage_rules.py                    # KNOWN_COMPONENTS, RuleBasedTriageClassifier(strategy="heuristic_fallback")
src/application/ports.py                      # TriageClassifierPort.classify(incident_id, raw_text) -> TriageResult
src/application/services.py                   # IncidentService(triage_classifier=None) -> classify_incident_report por defecto
src/adapters/outbound/langgraph_triage_agent.py  # LangGraphTriageAgent (StateGraph) + re-export de RuleBasedTriageClassifier
src/adapters/outbound/factory.py              # agente si GEMINI_API_KEY (pgvector si PostgreSQL), reglas si falta
src/adapters/inbound/api/schemas.py           # TriageResponse.strategy/similar_incident_ids; IncidentCreatedResponse.triage_strategy
src/adapters/inbound/api/app.py               # servicio por defecto = create_incident_service()
src/adapters/inbound/cli.py                   # triage/create usan create_incident_service()
src/adapters/inbound/mcp_server.py            # docstrings de triage_incident/create_incident
tests/conftest.py                             # autouse: elimina GEMINI_API_KEY (suite offline)
tests/test_spec_005_triage_agent.py
```

**Structure Decision**: `RuleBasedTriageClassifier` vive en el dominio (ADR-005 y Constitución I) y se re-exporta desde el módulo del agente, que lo usa como fallback.

## Design Notes

- **Grafo**: `retrieve_similar_incidents` (captura excepciones → lista vacía) → `reason_triage` (sin clave, error o salida inválida → marca `needs_fallback`) → arista condicional a `fallback_rule_based` o `END`. `classify()` además envuelve `graph.invoke` en `try/except` como red de seguridad.
- **Recuperación**: `search_similar(texto, limit=3, only_open=False, exclude_incident_id=id, min_similarity=0.45)`; IDs deduplicados y recortados a 3. Si hay repositorio, el prompt se enriquece con severidad, equipo y `duplicate_group_key` de cada referencia.
- **Validación de la salida del modelo**: severidad, equipo, componente (`KNOWN_COMPONENTS`), síntoma e impacto contra los literales del dominio; `tenant_leak` ⇒ `P0` + `Security-IAM`; firma kebab-case o se descarta.
- **LLM perezoso**: `ChatGoogleGenerativeAI(temperature=0, timeout=10, max_retries=1)` se crea en la primera invocación; las pruebas inyectan `structured_llm`.
- **Compatibilidad**: `IncidentService()` sin clasificador sigue devolviendo `strategy="heuristic"`; `IncidentCreatedResponse` deja de heredar `strategy` (usa `triage_strategy`) pero conserva todos los campos previos.

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| Base común `_TriageFields` en schemas | `triage_strategy` en creación sin duplicar 9 campos | Heredar de `TriageResponse` expondría `strategy` ambiguo junto a la estrategia de duplicados |
