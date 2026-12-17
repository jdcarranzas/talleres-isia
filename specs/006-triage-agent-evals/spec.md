# Feature Specification: Evaluación sistemática del Agente de Triaje frente al motor de reglas

**Feature Branch**: `006-triage-agent-evals`

**Created**: 2026-12-06

**Status**: Implemented

**Input**: User description: "Queremos evaluar cuantitativamente el desempeño del Agente de Triaje (`LangGraphTriageAgent`) frente al motor determinista por reglas (`RuleBasedTriageClassifier`) sobre los incidentes representativos del sistema, midiendo exactitud de severidad, exactitud de equipo, cumplimiento del contrato/estrategia y calidad de la justificación técnica con un juez LLM en nuestro servidor local de MLflow." (Respaldado por ADR-006 y Constitución v1.3.0.)

## Clarifications

### Session 2026-12-06

- Q: ¿Qué contiene el golden dataset y dónde vive? → A: Exactamente 10 casos etiquetados en `evals/datasets/triage_golden.json`, `TRIAGE-01` … `TRIAGE-10`. Los casos 01–07 reutilizan los reportes de la Semana 1 (`INC-1001`–`INC-1005`, `INC-1007`, `INC-1010`) conservando su `incident_id`. El 06 usa la redacción IDOR del Caso 4 de la Semana 3 ("otras empresas", sin "urgente" ni "502"). El 08 y el 09 vienen de los Casos 2 y 5 del Taller de la Semana 3, y el 10 es un caso nuevo de borde (Ingress de Kubernetes). Cada caso tiene la forma `{case_id, source, inputs: {incident_id, raw_text}, expectations: {severity, recommended_team, expected_agent_strategy, notes}}`.
- Q: ¿Qué etiquetas se usan cuando difieren del corpus histórico sembrado? → A: Prevalecen las etiquetas del requerimiento del Hito 006: `TRIAGE-03` y `TRIAGE-04` esperan `Backend-Core` aunque el corpus histórico de `db-eval` registre `Data-DBA` y `Platform-SRE` para `INC-1003` e `INC-1004`. Es una decisión consciente: la comparación mostrará cómo ambos clasificadores tratan estos casos.
- Q: ¿Qué cobertura mínima exige el dataset? → A: Los 4 niveles de severidad (`P0`–`P3`) y los 4 equipos válidos (`Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`) aparecen al menos una vez. `case_id` e `incident_id` son únicos. `expected_agent_strategy` es siempre `"langgraph_agent"`.
- Q: ¿Cuáles son las métricas y cuándo valen `yes`? → A: Cuatro, todas con veredicto binario `yes`/`no` (MLflow agrega su media como `<métrica>/mean`). (1) `severity_exact_match`: severidad obtenida = esperada. (2) `team_exact_match`: equipo obtenido = esperado. (3) `domain_contract_and_strategy`: severidad ∈ `P0`–`P3`, equipo ∈ los 4 válidos **y** `strategy` = `expected_agent_strategy`. Por diseño, el *baseline* (`heuristic_baseline`) y cualquier degradación silenciosa del agente a `heuristic_fallback` valen `no`, cada uno con un motivo distinto. (4) `triage_rationale_quality`: juez LLM.
- Q: ¿Qué evalúa el juez y con qué modelo? → A: El juez evalúa si el `rationale` se fundamenta exclusivamente en el reporte y en los incidentes similares recuperados, si evita alucinaciones y si justifica de forma coherente la severidad y el equipo **elegidos**. No recibe la verdad de referencia, para no duplicar las métricas exactas. Usa el modelo `gemini:/<GEMINI_JUDGE_MODEL>` (por defecto `gemini-2.5-flash`), responde `yes`/`no` y genera su razonamiento antes del veredicto.
- Q: ¿Qué corridas se comparan? → A: Dos corridas nombradas en el experimento `incidentops-triage-evals` del servidor indicado por `MLFLOW_TRACKING_URI` (por defecto `http://localhost:5000`). `triage_rules_baseline` usa el motor de reglas con `strategy="heuristic_baseline"`. `triage_langgraph_agent` usa el agente con búsqueda semántica sobre `db-eval`. Nota: el requerimiento menciona `strategy_name="heuristic_baseline"`, pero el constructor vigente del motor de reglas recibe `strategy`; como `src/` no se modifica, se usa `strategy="heuristic_baseline"`.
- Q: ¿Qué entorno de datos usa el agente? → A: Antes de evaluar se prepara `db-eval` con la siembra reproducible del corpus canónico existente (8 incidentes con embeddings). La base operativa `db` nunca se toca: `EVAL_DATABASE_URL` debe apuntar a una base cuyo nombre termine en `_eval` y que sea distinta de `DATABASE_URL`.
- Q: ¿Cómo se ejecuta rápido y sin juez? → A: Con `--skip-judge` solo corren las 3 métricas deterministas. Sin `GEMINI_API_KEY`, o con un entorno de evaluación inseguro, el runner termina con código `2` y un mensaje en `stderr`, sin crear corridas.
- Q: ¿Qué se prueba automáticamente? → A: Todo de forma 100 % offline: el dataset, las métricas deterministas, la construcción del juez (sin invocarlo) y una corrida comparativa completa con `--skip-judge` sobre un almacén MLflow local temporal, con dobles de prueba para la siembra, la búsqueda semántica y el modelo del agente.

### Session 2026-12-06 (post-auditoría de calibración, `docs/bitacoras/EVALS_LOG.md`)

- Q: ¿Por qué no aparecía la media del juez en las corridas? → A: Con `feedback_value_type=Literal["yes", "no"]`, `make_judge` (MLflow 3.18) crea el juez con `aggregations=[]`, así que no se agregaba. Ambos jueces (`triage_rationale_quality` y `dedup_rationale_groundedness`) fijan ahora `aggregations=["mean"]` y registran `<juez>/mean`.
- Q: ¿Por qué las trazas de los agentes mostraban la llamada cruda a Gemini? → A: `evaluate` activa el autologging y, al ver que `predict_fn` ya produce spans (los del SDK `google-genai`), no lo envuelve. Los runners trazean `predict_fn` explícitamente, así que cada caso tiene `predict_fn` como raíz y las llamadas al LLM y a los embeddings quedan como spans hijos.
- Q: ¿Qué cambia en la rúbrica del juez (v2)? → A: La auditoría v1 dio 50 % de acuerdo y κ = −0.19, con 4 FN por exigir un equipo explícito sin conocer el enrutamiento y 1 FP por no contrastar el rationale con `impact_scope`. La v2 añade la tabla de enrutamiento del dominio, admite la justificación implícita del equipo, añade coherencia interna con los campos estructurados, exige evaluar C1–C5 antes del veredicto e incluye 2 ejemplos **sintéticos**, nunca casos del golden dataset. La versión se registra como `judge_rubric_version`.
- Q: ¿Cómo se repite la auditoría sin que cambie lo auditado? → A: `evals/datasets/triage_judge_calibration.json` congela las 10 salidas auditadas del agente con su veredicto humano. La calibración vuelve a calificarlas con el juez (rúbrica `v1` o `v2`), calcula TP/TN/FP/FN, el acuerdo y la κ de Cohen, y registra la corrida `triage_judge_calibration_<versión>` en `incidentops-triage-judge-calibration`. Si el juez no emite veredicto en algún caso (cuota, red), aborta con código `2` en lugar de reportar una matriz parcial.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Dataset de referencia confiable (Priority: P1) 🎯 MVP

El equipo de Plataforma necesita un conjunto fijo de incidentes representativos y etiquetados para que toda comparación entre clasificadores parta de la misma verdad de referencia.

**Independent Test**: Cargar el dataset y verificar su forma y su cobertura sin red ni contenedores.

**Acceptance Scenarios**:

1. **Given** el golden dataset de triaje del Hito 006, **When** el equipo lo carga para evaluar, **Then** contiene exactamente 10 casos con identificadores únicos, cada uno con un reporte no vacío y una severidad, un equipo y la estrategia `langgraph_agent` esperados. Además cubre las severidades `P0`, `P1`, `P2` y `P3` y los equipos `Backend-Core`, `Platform-SRE`, `Data-DBA` y `Security-IAM`, e incluye la trampa léxica "hoy mismo" (`TRIAGE-02` → `P2`/`Security-IAM`) y el caso de borde de Ingress (`TRIAGE-10` → `P1`/`Platform-SRE`).

### User Story 2 - Métricas exactas de severidad y equipo (Priority: P1)

Operaciones quiere saber en cuántos casos cada clasificador asigna la severidad y el equipo correctos.

**Acceptance Scenarios**:

2. **Given** un caso cuya verdad de referencia es `P0` para `Backend-Core`, **When** se califica una clasificación `P0`/`Backend-Core`, **Then** `severity_exact_match` y `team_exact_match` valen `yes`. **And when** se califica una clasificación `P1`/`Platform-SRE`, **then** ambas valen `no` con un motivo que muestra el valor obtenido y el esperado.

### User Story 3 - Contrato del dominio y degradación silenciosa (Priority: P1)

Plataforma necesita detectar cuándo una salida se sale del vocabulario del dominio o cuándo el agente respondió en realidad con el respaldo heurístico sin que nadie lo notara.

**Acceptance Scenarios**:

3. **Given** que se espera la estrategia `langgraph_agent`, **When** se califica una clasificación válida emitida por el agente, **Then** `domain_contract_and_strategy` vale `yes`. **When** la severidad es `P9` o el equipo es `Frontend-Team`, **then** vale `no` y el motivo nombra el literal inválido. **When** la estrategia es `heuristic_fallback`, **then** vale `no` y el motivo señala la degradación silenciosa. **When** es `heuristic_baseline`, **then** vale `no` y el motivo la identifica como *baseline* determinista.

### User Story 4 - Juez LLM parametrizable (Priority: P2)

Plataforma quiere elegir el modelo juez por configuración sin cambiar código, y verificarlo sin gastar cuota.

**Acceptance Scenarios**:

4. **Given** que no hay red ni `GEMINI_API_KEY`, **When** se construye el juez `triage_rationale_quality` sin indicar modelo, **Then** usa `gemini:/gemini-2.5-flash`. **And given** `GEMINI_JUDGE_MODEL=gemini-2.5-pro`, **then** usa `gemini:/gemini-2.5-pro`. Un modelo explícito prevalece sobre la variable, y ninguna construcción realiza llamadas de red.

### User Story 5 - Comparación en MLflow sin tocar el negocio (Priority: P1)

El equipo necesita ver lado a lado el *baseline* y el agente en su servidor MLflow, sobre un entorno de datos aislado.

**Acceptance Scenarios**:

5. **Given** un entorno de evaluación aislado (`db-eval` preparado) y un servidor MLflow, **When** se ejecuta la evaluación comparativa con `--skip-judge`, **Then** el experimento `incidentops-triage-evals` contiene exactamente las corridas `triage_rules_baseline` y `triage_langgraph_agent`, cada una con las 10 evaluaciones y las métricas `severity_exact_match/mean`, `team_exact_match/mean` y `domain_contract_and_strategy/mean`. La corrida del *baseline* registra `domain_contract_and_strategy/mean = 0`, el entorno se preparó una sola vez antes de las corridas y ningún archivo de `src/` cambió. **And given** que falta `GEMINI_API_KEY` o que `EVAL_DATABASE_URL` apunta a la base operativa, **when** se ejecuta, **then** termina con código `2` sin crear corridas.

### User Story 6 - Auditoría periódica del juez contra juicio humano (Priority: P2)

Plataforma necesita saber si el juez LLM es confiable antes de usarlo para aceptar cambios de modelo o de *prompt*.

**Acceptance Scenarios**:

6. **Given** las salidas congeladas del agente con un veredicto humano por caso, **When** se calibra el juez, **Then** se obtienen TP, TN, FP y FN, el acuerdo simple y la κ de Cohen, registrados en MLflow con la versión de la rúbrica. Por ejemplo, la auditoría v1 da 5/0/1/4, 50 % y κ ≈ −0.19, y un juez que siempre dice `yes` obtiene 90 % con κ = 0. **And given** que el juez no emite veredicto en algún caso, **then** la calibración se aborta sin reportar una matriz parcial.

### Edge Cases

- Salida sin `severity`, `recommended_team` o `strategy` (por ejemplo, un error del clasificador) → las métricas responden `no` con motivo, nunca lanzan excepción.
- El agente degrada al motor de reglas a mitad de la corrida → sus casos cuentan `no` en `domain_contract_and_strategy` aunque acierten severidad y equipo.
- Un caso del dataset con llaves de `inputs` distintas de `incident_id` y `raw_text` → la carga falla con un error que nombra el caso.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: El golden dataset MUST tener 10 casos etiquetados con la forma y la cobertura acordadas en *Clarifications*.
- **FR-002**: MUST existir las métricas deterministas `severity_exact_match`, `team_exact_match` y `domain_contract_and_strategy` con veredicto `yes`/`no` y un motivo legible.
- **FR-003**: MUST existir el juez `triage_rationale_quality` sobre `gemini:/<GEMINI_JUDGE_MODEL>` (por defecto `gemini-2.5-flash`), con veredicto `yes`/`no` y razonamiento previo.
- **FR-004**: La evaluación MUST registrar las corridas `triage_rules_baseline` y `triage_langgraph_agent` en el experimento `incidentops-triage-evals`, con sus parámetros (clasificador, dataset, modelos, juez activo).
- **FR-005**: Antes de evaluar, MUST prepararse `db-eval` con el corpus canónico, sin alterar la base operativa.
- **FR-006**: `--skip-judge` MUST omitir el juez y ejecutar solo las métricas deterministas.
- **FR-007**: La feature MUST NOT modificar ningún archivo de `src/`.
- **FR-008**: La media de cada juez MUST registrarse como métrica de la corrida y cada caso MUST quedar trazado con `predict_fn` como raíz.
- **FR-009**: MUST existir una calibración repetible del juez frente al veredicto humano (matriz 2×2, acuerdo y κ) sobre salidas congeladas.

### Non-Functional Requirements

- **RNF-001 Pruebas offline**: toda la suite (`uv run pytest -v`) corre sin red, Docker, servidor MLflow ni `GEMINI_API_KEY`.
- **RNF-002 Aislamiento**: `mlflow` sigue prohibido en el dominio, la aplicación y los adaptadores primarios (`uv run ruff check src/` en verde).
- **RNF-003 Reproducibilidad**: misma siembra y mismo dataset en cada corrida; los resultados se registran de forma persistente en MLflow.

### Key Entities

- **Caso golden**: reporte de entrada + verdad de referencia (severidad, equipo, estrategia esperada, notas).
- **Corrida de evaluación**: clasificador evaluado + parámetros + métricas agregadas + veredictos por caso.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Los 6 escenarios pasan como pruebas automatizadas offline en `tests/test_week4_triage_evals.py`.
- **SC-004**: La calibración del juez vigente alcanza κ ≥ 0.6 antes de usar `triage_rationale_quality/mean` como compuerta de aceptación.
- **SC-002**: Las pruebas previas (Semanas 1–4) pasan sin cambios y `uv run ruff check src/` termina en `All checks passed!`.
- **SC-003**: Con `docker compose --profile eval up -d`, una ejecución real deja en MLflow las dos corridas comparables con las 3 métricas deterministas (4 con el juez).

## Assumptions

- El corpus canónico sembrado en `db-eval` es el ya usado por la suite de duplicados (8 incidentes de la Semana 1). Los casos 01–07 conservan su `incident_id` y el agente excluye el propio reporte de la búsqueda de similares, así que no recupera su propia etiqueta.
- Los veredictos del juez se auditan periódicamente contra juicio humano (Constitución VII); esa auditoría es un proceso manual fuera de esta feature.
