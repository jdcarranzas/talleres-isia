---
description: "Tareas para 006-triage-agent-evals"
---

# Tasks: Evaluación sistemática del Agente de Triaje frente al motor de reglas

**Input**: `/specs/006-triage-agent-evals/` (spec.md, plan.md)

**Prerequisites**: ADR-006 aceptado, `.specify/memory/constitution.md` v1.3.0 y fila H006 en `docs/ROADMAP.md`.

## Phase 1: Setup

- [x] T001 Verificar `mlflow` en `pyproject.toml`, servicios `db-eval` y `mlflow` bajo `profiles: ["eval"]` en `docker-compose.yml`, prohibición `mlflow` (`TID251`) en los tres `ruff.toml` y `GEMINI_JUDGE_MODEL` en `.env.example` (sin `uv add` nuevo)

## Phase 2: Foundational (bloquea todas las historias)

- [x] T002 Crear `evals/datasets/triage_golden.json` con los 10 casos `TRIAGE-01`…`TRIAGE-10`
- [x] T003 Crear el esqueleto de `tests/test_week4_triage_evals.py` (dobles: store semántico en memoria, LLM estructurado falso, siembra falsa)

## Phase 3: User Story 1 — Dataset de referencia (P1) 🎯 MVP

- [x] T004 [US1] Escenario 1: forma, unicidad y cobertura P0–P3 / 4 equipos
- [x] T005 [US1] `load_triage_dataset()` en `evals/run_triage_eval.py` (valida llaves de `inputs`)

## Phase 4: User Stories 2 y 3 — Métricas deterministas (P1)

- [x] T006 [P] [US2] Escenario 2: positivos y negativos de `severity_exact_match` y `team_exact_match`
- [x] T007 [P] [US3] Escenario 3: literales inválidos, `heuristic_fallback`, `heuristic_baseline` y camino feliz
- [x] T008 [US2] [US3] Implementar los 3 `@scorer` en `evals/scorers/triage_scorers.py`

## Phase 5: User Story 4 — Juez LLM (P2)

- [x] T009 [US4] Escenario 4: construcción offline con modelo por defecto, `GEMINI_JUDGE_MODEL` y argumento explícito
- [x] T010 [US4] `build_triage_rationale_judge()` con `make_judge` y re-exportes en `evals/scorers/__init__.py`

## Phase 6: User Story 5 — Corridas comparativas (P1)

- [x] T011 [US5] Escenario 5: corrida `--skip-judge` sobre MLflow SQLite temporal (2 corridas, 10 evaluaciones, métricas, `src/` intacto) y salidas con código `2`
- [x] T012 [US5] `make_predict_fn`, `_build_classifiers`, `_run_params`, `run()` y `main()` en `evals/run_triage_eval.py`

## Phase 7: Auditoría de calibración y correcciones (post-implementación)

- [x] T014 [US5] Registrar la media de ambos jueces (`aggregations=["mean"]`) y trazear `predict_fn` en `run_triage_eval.py` y `run_dedup_eval.py`; `inspect_eval` ignora trazas sin evaluaciones
- [x] T015 [US4] Rúbrica v2 de `triage_rationale_quality` (enrutamiento, C1–C5, ejemplos sintéticos) con `JUDGE_RUBRIC_VERSION` registrado como parámetro
- [x] T016 [US6] Escenario 6 + `evals/datasets/triage_judge_calibration.json` + `evals/calibrate_triage_judge.py` (matriz 2×2, κ, aborto ante errores del juez)
- [x] T017 [US6] Recalibrar la rúbrica v2 sobre las salidas congeladas y documentar la matriz, el acuerdo y κ en `docs/bitacoras/EVALS_LOG.md`

> Seguimiento fuera de esta feature (sin consumir más cuota de Gemini en el hito): relanzar `run_dedup_eval`/`run_triage_eval` con las correcciones y calibrar `--rubric v1` con el mismo modelo juez que la v2.

## Phase 8: Polish

- [x] T013 `uv run ruff check src/` y `uv run pytest -v` en verde; actualizar `AGENTS.md` y `README.md` con el comando de la suite

## Dependencies

Setup → Foundational (T002–T003) → US1 → US2/US3 → US4 → US5 → Polish → auditoría (T014–T017). T006 y T007 son paralelos.
