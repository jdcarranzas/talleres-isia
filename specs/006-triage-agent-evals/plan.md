# Implementation Plan: Evaluación sistemática del Agente de Triaje frente al motor de reglas

**Branch**: `006-triage-agent-evals` | **Date**: 2026-12-06 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/006-triage-agent-evals/spec.md`

## Summary

Añadir en `evals/` una suite MLflow 3 que compara `RuleBasedTriageClassifier(strategy="heuristic_baseline")` con `LangGraphTriageAgent` (búsqueda semántica `PgVectorIncidentSemanticStore` sobre `db-eval`). La suite tiene 10 casos golden, 3 *scorers* deterministas (`@scorer`) y un juez `make_judge` sobre `gemini:/<GEMINI_JUDGE_MODEL>`. El runner reutiliza `prepare_eval_environment()` de `evals/seed_corpus.py` y sigue el patrón ya probado de `evals/run_dedup_eval.py`. No se toca `src/`.

## Technical Context

**Language/Version**: Python ≥ 3.10
**Primary Dependencies**: `mlflow>=3.14` (ya en `pyproject.toml`, servidor `v3.18.0`, ADR-006); sin dependencias nuevas
**Storage**: `db-eval` (PostgreSQL + pgvector, `:5433/incidentops_eval`) y MLflow con *backend* SQLite en volumen, ambos bajo `profiles: ["eval"]`
**Testing**: pytest 100 % offline: *scorers* invocados directamente, juez solo construido, corrida completa con `--skip-judge` sobre `sqlite:///<tmp>/mlflow.db`, siembra falsa, store semántico en memoria y LLM estructurado falso inyectado en el agente
**Project Type**: suite de evaluación fuera del servicio (cliente de `src/`)
**Constraints**: `src/` sin cambios (hash verificado en prueba); `mlflow` prohibido por `TID251` en dominio, aplicación e inbound
**Scale/Scope**: 1 dataset, 1 módulo de *scorers*, 1 runner, 1 archivo de pruebas

## Constitution Check

| Principio (v1.3.0) | Cumplimiento |
| :--- | :--- |
| I. Dominio puro | Solo se consumen `VALID_SEVERITIES`/`VALID_TEAMS` y `RuleBasedTriageClassifier`; nada cambia. ✅ |
| II. Hexagonal | `evals/` importa `src/` como cliente; ningún módulo de `src/` importa `evals/` ni `mlflow`. ✅ |
| III. BDD | 6 escenarios → `tests/test_week4_triage_evals.py` (`test_bdd_s1`–`s6`). ✅ |
| IV. Persistencia | Sin cambios; la siembra usa `create_repository` sobre `db-eval`. ✅ |
| V. Verificación | `ruff check src/` + `pytest -v`. ✅ |
| VI. IA con fallback | El agente se usa tal cual; la degradación a `heuristic_fallback` se mide, no se oculta. ✅ |
| VII. Evaluación aislada | Código en `evals/`, perfil `eval`, guarda de `EVAL_DATABASE_URL`, *scorers* deterministas + juez parametrizado, pruebas offline y calibración humano-vs-juez repetible. ✅ |

## Project Structure

### Documentation (this feature)

```text
specs/006-triage-agent-evals/
├── spec.md
├── plan.md
└── tasks.md
```

### Source Code (repository root)

```text
evals/datasets/triage_golden.json      # 10 casos TRIAGE-01..10
evals/scorers/triage_scorers.py        # severity_exact_match, team_exact_match, domain_contract_and_strategy,
                                       # build_triage_rationale_judge
evals/scorers/__init__.py              # re-exporta los scorers de triaje junto a los de duplicados
evals/run_triage_eval.py               # load_triage_dataset, make_predict_fn (trazeado), run(), main(--skip-judge)
evals/datasets/triage_judge_calibration.json  # 10 salidas congeladas del agente + veredicto humano
evals/calibrate_triage_judge.py        # matriz 2×2, acuerdo y κ de Cohen; --rubric v1|v2
tests/test_week4_triage_evals.py       # escenarios BDD s1–s6 offline
```

**Structure Decision**: Se replica la forma de la suite de duplicados (`run_dedup_eval.py` + `dedup_scorers.py`) para que ambas suites se lean igual. La siembra se reutiliza sin cambios: el corpus canónico de 8 incidentes también sirve de historial para el agente de triaje.

## Design Notes

- **Contrato de `outputs`**: `make_predict_fn(classifier)` devuelve un `dict` JSON-serializable con `incident_id`, `severity`, `component`, `recommended_team`, `symptom_category`, `impact_scope`, `rationale`, `strategy`, `similar_incident_ids` (lista) y `duplicate_group_key`. `predict_fn(incident_id, raw_text)` recibe los `inputs` como *kwargs* (convención de `mlflow.genai.evaluate`).
- **Scorers robustos**: leen con `.get()`. Un campo ausente produce `no` con motivo, nunca una excepción.
- **`domain_contract_and_strategy`**: primero valida literales (severidad y equipo) y después la estrategia, con motivos diferenciados para `heuristic_fallback` (degradación silenciosa), `heuristic_baseline`/`heuristic` (*baseline*) y cualquier otro valor.
- **Juez**: instrucciones con `{{ inputs }}` y `{{ outputs }}` solamente (sin `{{ expectations }}`), `feedback_value_type=Literal["yes", "no"]` y `generate_rationale_first=True`. El modelo se resuelve en este orden: argumento → `GEMINI_JUDGE_MODEL` → `gemini-2.5-flash`.
- **Runner inyectable**: `run(skip_judge, tracking_uri=None, classifiers=None, prepare_environment=prepare_eval_environment)`. Las pruebas inyectan clasificadores, siembra y URI de seguimiento local. En producción `_build_classifiers(eval_dsn)` compone repositorio, store pgvector, agente y *baseline*. Las importaciones de adaptadores *outbound* son perezosas para no requerir PostgreSQL en las pruebas.
- **Parámetros por corrida**: `classifier`, `strategy_label`, `dataset`, `seeded_corpus`, `eval_database`, `judge_enabled`, `judge_model` (si aplica), y `chat_model`/`embedding_model`/`similar_limit`/`similar_min_similarity` en la corrida del agente.
- **Salida**: tabla comparativa por consola de las métricas `*/mean` de ambas corridas.
- **Agregación del juez**: `make_judge` con `Literal["yes", "no"]` deja `aggregations=[]` en MLflow 3.18; se fuerza `["mean"]` en ambos jueces.
- **Trazas**: `predict_fn` se decora con `mlflow.trace(name="predict_fn", span_type=AGENT)`. Sin esto, el autologging de `google-genai` hace que `evaluate` asocie la llamada cruda al LLM como traza del caso.
- **Rúbrica v2 y calibración**: instrucciones con la tabla de enrutamiento generada desde `COMPONENT_TEAM`/`SECURITY_SYMPTOMS`, criterios C1–C5 y 2 ejemplos sintéticos; `RUBRICS = {"v1", "v2"}` permite recalibraciones A/B sobre el set congelado. La calibración aborta (código `2`) si hay casos sin veredicto.

## Complexity Tracking

Sin violaciones.
