---
description: "Tareas para 005-langgraph-triage-agent"
---

# Tasks: Triaje agéntico con respaldo determinista

**Input**: `/specs/005-langgraph-triage-agent/` (spec.md, plan.md)

**Prerequisites**: ADR-005 aceptado y `.specify/memory/constitution.md` v1.2.0.

## Phase 1: Setup

- [x] T001 Verificar `langgraph` y `langchain-google-genai` en `pyproject.toml` (sin `uv add` nuevo) y prohibiciones `TID251` vigentes en dominio/aplicación
- [x] T002 [P] Fixture autouse en `tests/conftest.py` que elimina `GEMINI_API_KEY` (suite offline)

## Phase 2: Foundational (bloquea todas las historias)

- [x] T003 Extender `TriageResult` con `strategy="heuristic"` y `similar_incident_ids=()` y añadir `VALID_SEVERITIES/SYMPTOMS/SCOPES` en `src/domain/models.py`
- [x] T004 Añadir `KNOWN_COMPONENTS` y `RuleBasedTriageClassifier` en `src/domain/triage_rules.py`
- [x] T005 Definir `TriageClassifierPort` en `src/application/ports.py`
- [x] T006 Inyectar `triage_classifier` en `IncidentService` y usarlo en `triage_incident` y `create_incident` (`src/application/services.py`)

## Phase 3: User Story 1 + 2 + 3 — Agente con historial y fallback (P1) 🎯 MVP

- [x] T007 [US1] Escribir escenarios 1–3 en `tests/test_spec_005_triage_agent.py` (doble semántico + LLM falso)
- [x] T008 [US1] Implementar `LangGraphTriageAgent` (`StateGraph`, `reason_triage`, validación) en `src/adapters/outbound/langgraph_triage_agent.py`
- [x] T009 [US2] Nodo `retrieve_similar_incidents` (abiertos y resueltos, 3, 0.45, tolerante a fallos)
- [x] T010 [US3] Nodo `fallback_rule_based` + arista condicional + red de seguridad en `classify()`
- [x] T011 Componer clasificador en `create_incident_service()` (`src/adapters/outbound/factory.py`)

## Phase 4: User Story 5 — Paridad REST ↔ CLI ↔ MCP (P1)

- [x] T012 [US5] Escribir escenario 5 (REST, CLI y MCP sobre el mismo servicio)
- [x] T013 [P] [US5] `strategy`, `triage_strategy` y `similar_incident_ids` en `src/adapters/inbound/api/schemas.py`
- [x] T014 [US5] `app.py` y `cli.py` componen con `create_incident_service()`
- [x] T015 [US5] Docstrings de `triage_incident` y `create_incident` en `src/adapters/inbound/mcp_server.py`

## Phase 5: User Story 4 — Entradas vacías (P2)

- [x] T016 [US4] Escribir escenario 4 (422 / exit 1 / ToolError sin tocar historial ni modelo)

## Phase 6: Polish

- [x] T017 `uv run ruff check src/` y `uv run pytest -v` en verde; actualizar `AGENTS.md`, `README.md` y `docs/ROADMAP.md` si aplica

## Dependencies

Setup → Foundational (T003–T006) → US1/US2/US3 → US5 → US4 → Polish.
