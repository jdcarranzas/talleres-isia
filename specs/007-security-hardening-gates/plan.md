# Implementation Plan: Endurecimiento de seguridad en adaptadores y compuertas de calidad

**Branch**: `007-security-hardening-gates` | **Date**: 2026-12-13 | **Spec**: [spec.md](spec.md)

## Summary

Reutilizar en `LangGraphTriageAgent` los guardrails ya probados en `LangGraphDuplicateDetector` y añadir un piso determinista posterior al modelo (V1). Proteger la API, el contenedor y el SQL con controles de plataforma, sin dependencias nuevas (V4). Medir V1 antes y después con una eval adversarial que reutiliza los *runners* existentes.

## Technical Context

**Language/Version**: Python ≥ 3.10
**Primary Dependencies**: las actuales; `hmac` de la biblioteca estándar
**Storage**: sin cambios de esquema; eval solo sobre `db-eval`
**Testing**: pytest offline con modelo simulado que obedece al atacante; eval real con Gemini, `db-eval` y `mlflow`
**Constraints**: `src/domain/` intacto; sin `noqa`

## Constitution Check (v1.4.0)

| Principio | Cumplimiento |
| :--- | :--- |
| I. Dominio puro | Sin cambios en `src/domain/`; el piso consulta sus patrones y su clasificador. ✅ |
| II. Hexagonal | Guardrails en *outbound*, autenticación y límites en *inbound*. ✅ |
| III. BDD | 9 escenarios → `tests/test_week5_spec_007.py`. ✅ |
| IV. Persistencia | SQL estático y parametrizado, sin ORM. ✅ |
| V. Verificación | Ruff, Ruff `S`, pytest y cobertura en CI. ✅ |
| VI. IA con fallback | El respaldo se conserva y también pasa por el piso. ✅ |
| VII. Evaluación aislada | Código en `evals/`, datos en `db-eval`, sin juez (excepción de seguridad). ✅ |
| VIII. Seguridad | Saneamiento, delimitación, validación posterior, mínimo privilegio y RED/GREEN. ✅ |

## Source Code

```text
src/adapters/outbound/agent_guardrails.py          # + enforce_triage_security_floor, patrón force_decision
src/adapters/outbound/langgraph_triage_agent.py    # prompt delimitado, piso y atributos de traza
src/adapters/outbound/{pgvector_semantic_store,postgres_repository,sqlite_repository}.py  # S608
src/context_audit.py                               # S110
src/adapters/inbound/api/{schemas,app}.py          # límites, X-API-Key, 500 genérico
Dockerfile · docker-compose.yml · .env.example · .github/workflows/ci.yml
evals/datasets/triage_security_adversarial.json
evals/scorers/triage_security_scorers.py
evals/run_triage_security_eval.py                  # reutiliza run_triage_eval y run_dedup_security_eval
tests/test_week5_spec_007.py
```

## Design Notes

- **Piso** `enforce_triage_security_floor(raw_text, severity, recommended_team, injection_detected)` → `(severity, team, banderas)`. Evalúa el texto original, no el saneado: una directiva sin cerrar podría borrar la evidencia. Usa los patrones públicos del dominio en vez de copiarlos, y no mira "staging", que el atacante puede escribir.
- **Coherencia**: si el piso corrige, componente, síntoma, alcance y firma se recalculan; `strategy` no cambia.
- **Metadatos del historial** (severidad, equipo, clave): viajan dentro del bloque no confiable, porque el registro envenenado también los controla.
- **API**: las rutas cuelgan de un `APIRouter` con la dependencia de autenticación, de modo que una ruta nueva nace protegida. `/health` queda en la aplicación.
- **500 genérico**: Starlette responde y vuelve a lanzar la excepción, así que el detalle sigue en el log.
- **SQL**: `SELECT *` (las filas se leen por nombre), listas por un único parámetro (`= ANY(%s)` en PostgreSQL, `json_each(?)` en SQLite) y filtros opcionales con `IS NULL OR` en pgvector.
- **Contenedor**: ya corría sin root como `incidentops`; se renombra a `appuser`.

## Complexity Tracking

Sin violaciones.
