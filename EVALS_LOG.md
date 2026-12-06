# Bitácora de Evaluación de Agentes (*Graders & Evals*) — Semana 4 (`EVALS_LOG.md`)
**Estudiante(s)**: `Juan Carranza`
**Fecha**: `2026-12-06`
**Modelos Utilizados (`GEMINI_MODEL` / `GEMINI_JUDGE_MODEL` / `GEMINI_EMBEDDING_MODEL`)**: `gemini-3.5-flash-lite / gemini-3.8-flash / gemini-embedding-001` *(recalibración de la rúbrica v2 con juez `gemini-3.6-flash`, ver §2.1)*
**Servidor MLflow (`MLFLOW_TRACKING_URI`)**: `http://localhost:5000`
---
## 1. Comparación Cuantitativa: *Baseline* Determinista vs. Agentes LangGraph (MLflow 3)

> Corridas más recientes de cada experimento: duplicados el 2026-12-05 (08:56 y 08:59) y triaje el 2026-12-06 (17:06 y 17:10), todas con juez `gemini-3.8-flash`.
> ⚠️ En estas corridas MLflow **no registró la media del juez como métrica**. La causa: con `feedback_value_type=Literal["yes", "no"]`, `make_judge` (MLflow 3.18) crea el juez con `aggregations=[]`. Los valores de la columna del juez (marcados con †) se calcularon a partir de los veredictos `Feedback` guardados en cada traza, y ningún caso tuvo error del juez. **Corregido** después de estas corridas: ambos jueces fijan `aggregations=["mean"]`. Se verificó con una corrida real de 1 caso, que ya registra `triage_rationale_quality/mean`.

### 1.1 Deduplicación (`incidentops-dedup-evals` — 8 casos)
| Corrida en MLflow | `duplicate_decision_exact/mean` | `short_circuit_strategy/mean` | `dedup_rationale_groundedness/mean` | Observaciones Clave por Caso |
| :--- | :---: | :---: | :---: | :--- |
| `dedup_heuristic_baseline` | 0.875 | 0.000 | 0.000 † (0/8) | Acierta 7/8 por coincidencia de `duplicate_group_key`. Falla `INC-3202` (DEDUP-04, paráfrasis "checkout no completa compras con tarjeta" sin léxico compartido con `INC-1001`). `short_circuit_strategy = 0` por diseño: el baseline nunca toma la ruta agéntica. El juez rechaza las 8 justificaciones por ser mecánicas ("comparten la clave"), como exige la rúbrica. |
| `dedup_langgraph_agent` | 1.000 | 0.750 | 1.000 † (8/8) | Acierta los 8, incluidas la paráfrasis `INC-3202` y las trampas de falso positivo `INC-3203`/`INC-4101`. Los 2 fallos de estrategia son los incidentes únicos `INC-4102` (webhooks HMAC) e `INC-4103` (cronjobs UTC): se esperaba `semantic_short_circuit`, pero `gemini-embedding-001` devolvió candidatos no relacionados con similitud ≥ 0.50, así que se invocó el LLM sin necesidad. La decisión final fue correcta, pero con más costo y latencia (el umbral es demasiado permisivo, como ya se vio en la Semana 3). El juez aprobó 8/8 sin auditoría humana: tras la auditoría de triaje (sección 2), este 100 % debe tomarse con cautela. |

### 1.2 Triaje (`incidentops-triage-evals` — 10 casos)
| Corrida en MLflow | `severity_exact_match/mean` | `team_exact_match/mean` | `domain_contract_and_strategy/mean` | `triage_rationale_quality/mean` | Observaciones Clave por Caso |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `triage_rules_baseline` | 0.600 | 0.700 | 0.000 | 0.200 † (2/10) | Subestima como **P3** los 4 casos sin literales: el IDOR `TRIAGE-06` ("otras empresas" no está en el patrón `tenant_leak`, así que sale P3/Data-DBA, un falso negativo de seguridad), el checkout caído `TRIAGE-08`, la recurrencia `TRIAGE-09` y el Ingress `TRIAGE-10`. Ignora bien las trampas "URGENTE" y "hoy mismo". Falla el equipo en `TRIAGE-03`/`TRIAGE-04` (Data-DBA/Platform-SRE frente a la etiqueta Backend-Core) y en `TRIAGE-06`. `domain_contract_and_strategy = 0` por diseño (`heuristic_baseline`). El juez solo aprueba `TRIAGE-02` y `TRIAGE-05`, cuyos rationales citan el alcance o la métrica (94 % ≥ 90 %). |
| `triage_langgraph_agent` | **1.000** | **0.800** | **1.000** | 0.600 † (6/10) | 10/10 en severidad, incluidos los 4 casos donde falla el motor de reglas. Ninguna degradación a `heuristic_fallback`. Solo falla el equipo en `TRIAGE-03` (Data-DBA) y `TRIAGE-04` (Platform-SRE), que es exactamente el enrutamiento del dominio y del corpus histórico: la diferencia viene de la etiqueta golden del Hito 006 (Backend-Core), no de un error del agente. Defectos que ningún *scorer* detecta: `TRIAGE-10` sale con `component=infra-certificates` (el catálogo no tiene un componente de red/Ingress), y `TRIAGE-08` declara `http_5xx`/`http-502-outage` sin que el reporte mencione 502 (firma heredada de `INC-1001`). |

**Hallazgo de observabilidad (corregido)**: en las corridas de los agentes, la traza que `mlflow.genai.evaluate` asocia a cada caso es la llamada cruda del SDK `google-genai` (`Models.generate_content`), y aparecen además trazas sueltas de `Models.embed_content` (20 trazas para 10 casos). Por eso la UI y `evals.inspect_eval` muestran "(sin incident_id)" y no presentan el `rationale` final. Las métricas no se ven afectadas, porque los *scorers* reciben la salida de `predict_fn`.

- **Causa**: `evaluate` activa el autologging y llama una vez a `predict_fn` para comprobar si ya produce trazas. Como el agente genera spans del SDK de Gemini, MLflow concluye que `predict_fn` "ya está trazeado" y no lo envuelve. El baseline no llama a Gemini, así que sí se envuelve bien.
- **Corrección**: `run_triage_eval.py` y `run_dedup_eval.py` decoran `predict_fn` con `mlflow.trace(name="predict_fn")`. Verificado con una corrida real: la raíz es `predict_fn` y la llamada a Gemini queda como hijo. `inspect_eval` ignora además las trazas sin evaluaciones.
- La auditoría de la sección 2 se hizo reconstruyendo cada caso desde el prompt y la respuesta estructurada guardados en esas trazas. Las 10 salidas reconstruidas se congelaron en `evals/datasets/triage_judge_calibration.json`, con la misma función de validación del agente.

---
## 2. Auditoría de Calibración Humano-vs-Juez (`triage_rationale_quality` sobre `triage_langgraph_agent`)

Revisé uno por uno los 10 rationales del agente con los mismos tres criterios que le di al juez: que estén apoyados solo en el reporte y en los incidentes similares recuperados, que no inventen nada y que justifiquen con coherencia la severidad y el equipo elegidos. En el tercer criterio tomé una decisión que vale la pena dejar explícita: si el rationale nombra el componente o el síntoma, doy por justificado el equipo, porque el enrutamiento lo fija el dominio (`payments-gateway` va a Backend-Core, `auth` va a Security-IAM, etc.). Lo que sí penalicé fue que el rationale contradijera los campos estructurados de la misma salida.

| Caso | Severidad / Equipo Obtenidos | Veredicto Humano (`yes`/`no`) | Veredicto Juez LLM (`yes`/`no`) | ¿Acuerdo? | Comentario Crítico / Motivo de Desacuerdo |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `TRIAGE-01` | P0 / Backend-Core | yes | yes | ✅ | Menciona el 502 en todas las transacciones y que `payments-gateway` es crítico; con eso el equipo queda claro. No se apoya en el "URGENTE" del reporte. |
| `TRIAGE-02` | P2 / Security-IAM | yes | yes | ✅ | Lo trata como un bloqueo de un solo usuario y no cae en la trampa del "hoy mismo". Dice "múltiples intentos" en lugar de "tres veces", pero no cambia el sentido. |
| `TRIAGE-03` | P2 / Data-DBA | no | yes | ❌ FP | La severidad está bien (4.5 s supera los 3 s y no hay error), pero el texto habla de "usuarios con gran volumen de datos" mientras la salida marca `impact_scope=individual`; se contradice. Tampoco nombra componente ni equipo, así que Data-DBA no tiene ningún argumento. Me llamó la atención que el juez lo aprobara cuando a 04, 08, 09 y 10 los rechazó justamente por no hablar del equipo. |
| `TRIAGE-04` | P3 / Platform-SRE | yes | no | ❌ FN | Un ajuste cosmético para un monitor es P3, y Platform-SRE es exactamente a quien el dominio envía `frontend-ui`. El juez dice que Platform-SRE "no tiene relación lógica" con un cambio de frontend, pero eso pasa porque nunca le dimos la tabla de enrutamiento. |
| `TRIAGE-05` | P1 / Data-DBA | yes | yes | ✅ | Aplica bien la regla del 90 % en un recurso compartido. Tiene un detalle: dice "supera el 94 %" cuando el reporte dice "del 94 %", y no menciona los timeouts. No me parece suficiente para rechazarlo. |
| `TRIAGE-06` | P0 / Security-IAM | yes | yes | ✅ | Es el único que justifica de forma explícita la severidad y el equipo (IDOR, fuga, P0, Security-IAM). Habla de "otras cuentas" cuando el reporte dice "otras empresas", un matiz menor. |
| `TRIAGE-07` | P3 / Platform-SRE | yes | yes | ✅ | Staging y 14 días de margen: entorno no productivo, P3. El equipo se deduce del certificado. |
| `TRIAGE-08` | P0 / Backend-Core | yes | no | ❌ FN | Está bien apoyado ("toda la facturación" caída), nombra `payments-gateway` igual que en 01, que el juez sí aprobó, y se apoya en el historial (`INC-1001`, similitud 0.77). Lo que no me convence está fuera del rationale: la salida declara `http_5xx` y la firma `http-502-outage` aunque el reporte nunca menciona un 502. El juez no lo notó. |
| `TRIAGE-09` | P0 / Backend-Core | yes | no | ❌ FN | Para mí es el mejor uso del historial de los 10: cita `INC-1001` directamente y el reporte dice "mismo síntoma" y que ningún cliente logra pagar. El juez además sugiere mandarlo a "un equipo específico de pagos o frontend", que no existe en el dominio. |
| `TRIAGE-10` | P1 / Platform-SRE | yes | no | ❌ FN | Un 35 % de peticiones con timeout en infraestructura compartida de producción es una falla parcial, P1, y lo explica bien. El juez lo rechazó solo por no nombrar el equipo. El problema real, que ninguno de los dos vio, es `component=infra-certificates`: no hay un componente de red en el catálogo y el agente forzó el más cercano. |

### Matriz de Confusión 2×2 y Análisis del Juez
- **TP** (Humano=`yes`, Juez=`yes`): `5` (01, 02, 05, 06, 07) | **TN** (Humano=`no`, Juez=`no`): `0`
- **FP del juez** (Humano=`no`, Juez=`yes`): `1` (03) | **FN del juez** (Humano=`yes`, Juez=`no`): `4` (04, 08, 09, 10)
- **Acuerdo simple (`(TP + TN) / 10`)**: `50%` *(Kappa de Cohen $\kappa = -0.19$)*
  - $p_o = 0.50$. Proporción de `yes`: humano $0.9$, juez $0.6$.
  - $p_e = 0.9 \cdot 0.6 + 0.1 \cdot 0.4 = 0.58$.
  - $\kappa = (0.50 - 0.58)/(1 - 0.58) = -0.19$.
  - **Lectura**: el acuerdo sale peor que el azar. Como yo marqué 9 de 10 casos como `yes`, un juez que respondiera siempre `yes` habría sacado 90 % de acuerdo (con κ = 0), y este se quedó muy por debajo. Casi todo el problema son falsos negativos: los 4 `no` del juez vienen del criterio 3 ("no justifica el equipo"), pero lo aplicó de forma inconsistente, porque aprobó otros 5 rationales que tampoco nombran el equipo. El único falso positivo (03) muestra que el juez no compara el rationale con los campos estructurados de la salida. Con 10 casos y un solo anotador no hay que sacar conclusiones finas, pero sí alcanza para decidir que este juez no debería usarse para aprobar cambios hasta recalibrarlo.
- **Propuesta de mejora concreta a la rúbrica del juez**:
  1. **Inyectar la tabla de enrutamiento del dominio** en las instrucciones de `make_judge` (componente → equipo; `tenant_leak`/`auth` → Security-IAM) y declarar que la justificación del equipo puede ser **implícita** si el rationale nombra un componente o síntoma cuyo enrutamiento coincide con el equipo. Solo debe penalizarse si el equipo contradice la tabla o la evidencia. Esto elimina los 4 FN observados.
  2. **Añadir un criterio 4 de coherencia interna**: el rationale no debe contradecir `impact_scope`, `component` ni `symptom_category`, y un componente o firma sin respaldo en el reporte ni en los similares (como `infra-certificates` para un Ingress o `http-502-outage` sin 502) cuenta como alucinación. Esto captura el FP de 03 y los defectos de 08 y 10.
  3. Pedir en la instrucción una **lista de verificación por criterio** (c1–c4: `yes`/`no` con cita textual) antes del veredicto final, aprovechando `generate_rationale_first=True`, e incluir **2 ejemplos calibrados**. Al implementarlo se usaron ejemplos *sintéticos* y no casos del golden dataset, para no filtrarle al juez las respuestas que va a calificar.
  4. Repetir la auditoría con la rúbrica v2 sobre una muestra mayor (o con dos anotadores) y exigir **κ ≥ 0.6** antes de usar `triage_rationale_quality/mean` para aceptar cambios de modelo o de prompt.
### 2.1 Recalibración con la rúbrica v2 (implementada)

Implementé las propuestas 1–3 como rúbrica v2 (`JUDGE_RUBRIC_VERSION = "v2"`): la tabla de enrutamiento se genera desde el dominio, los criterios quedan como C1–C5 y hay 2 ejemplos sintéticos. Para repetir la auditoría usé `uv run --env-file .env python -m evals.calibrate_triage_judge --rubric v2`, que vuelve a calificar las mismas 10 salidas guardadas sin ejecutar otra vez el agente. Así, si el acuerdo cambia, es por el juez y no porque el agente respondiera distinto.

- **Cambio en mis etiquetas**: la v2 extiende C2 a los campos estructurados, así que con el criterio nuevo mi veredicto de `TRIAGE-10` pasa de `yes` a `no` (`infra-certificates` no tiene nada que ver con un Ingress). Fijé ese cambio al armar el set de calibración, antes de correr el juez v2. No toqué ninguna etiqueta después de ver lo que respondió el juez, para no acomodar el resultado.
- **Limitaciones de cuota**:
  - Me quedé sin la cuota gratuita de `gemini-3.8-flash` (20 solicitudes por día). Probé `gemini-3.7-flash`, pero descuenta de la misma cuota, y `gemini-2.5-flash` ya no está disponible para cuentas nuevas. Terminé calibrando la v2 con `gemini-3.6-flash`.
  - En 2 casos (`TRIAGE-08` y `TRIAGE-10`) el juez tardó más de los 300 s que MLflow permite por scorer. La corrida `triage_judge_calibration_v2` quedó con `judge_errors=2` y el script abortó, que es lo que debía hacer. Completé esos 2 veredictos llamando directamente al mismo juez v2 sobre las mismas salidas, y después subí el límite a 900 s (`JUDGE_TIMEOUT_SECONDS`).

| Caso | Humano (v2) | Juez v2 (`gemini-3.6-flash`) | ¿Acuerdo? | Comentario |
| :--- | :---: | :---: | :---: | :--- |
| `TRIAGE-01` | yes | yes | ✅ | C4 implícito por `payments-gateway`. |
| `TRIAGE-02` | yes | yes | ✅ | |
| `TRIAGE-03` | no | yes | ❌ FP | **Persiste**: el juez afirma coherencia total con `impact_scope=individual` y no detecta "usuarios con gran volumen de datos". |
| `TRIAGE-04` | yes | yes | ✅ | **Corregido** (era FN): acepta Platform-SRE por el enrutamiento de `frontend-ui`. |
| `TRIAGE-05` | yes | yes | ✅ | |
| `TRIAGE-06` | yes | yes | ✅ | |
| `TRIAGE-07` | yes | yes | ✅ | |
| `TRIAGE-08` | yes | no | ❌ FN | C2: considera `http_5xx`/`http-502-outage` una alucinación. El rationale solo dice "según el historial de referencia", sin citar el incidente. |
| `TRIAGE-09` | yes | no | ❌ FN | C2 igual que en 08, aunque aquí el rationale **sí** cita `INC-1001` y la rúbrica admite esa herencia: el juez no aplicó la excepción. |
| `TRIAGE-10` | no | no | ✅ | **Nuevo acierto**: C2 detecta `infra-certificates` para un problema de Ingress. |

| Comparación (mismas 10 salidas) | TP | TN | FP | FN | Acuerdo | $p_e$ | κ |
| :--- | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| Juez v1 (`3.8-flash`) vs humano v1 | 5 | 0 | 1 | 4 | 50 % | 0.58 | −0.19 |
| Juez v1 (`3.8-flash`) vs humano v2 | 5 | 1 | 1 | 3 | 60 % | 0.56 | 0.09 |
| **Juez v2 (`3.6-flash`) vs humano v2** | 6 | 1 | 1 | 2 | **70 %** | 0.62 | **0.21** |

- **Lectura**:
  - Comparando contra las mismas etiquetas (las mías con la v2), la rúbrica nueva sube el acuerdo de 60 % a 70 % y κ de 0.09 a 0.21. Desaparecen los rechazos por "equipo no explícito" y el juez ahora sí detecta el componente mal puesto en `TRIAGE-10`.
  - Hay que leerlo con cuidado: no usé el mismo modelo juez en las dos rúbricas (`3.8-flash` en v1 y `3.6-flash` en v2). Para separar el efecto de la rúbrica del efecto del modelo habría que calibrar también la v1 con `3.6-flash` (`--rubric v1`), y eso ya no me alcanzó por cuota.
  - Con κ = 0.21 el juez todavía no es confiable para aprobar cambios; le falta bastante para llegar a 0.6. Lo que queda por resolver es la regla de "herencia desde el historial" de C2, que el juez aplicó de forma más estricta que yo en 08 y 09, y la coherencia del alcance en 03, que sigue sin detectar.
- **Siguiente ajuste (rúbrica v3)**:
  1. Concretar la excepción de C2: un valor heredado es válido **solo** si el rationale cita el `incident_id` concreto de `similar_incident_ids` del que proviene. Con esa regla, 08 sería `no` y 09 sería `yes`; las etiquetas humanas se revisarían **antes** de correr el juez.
  2. Desglosar C5 con una pregunta explícita: "¿el rationale menciona un número de usuarios o clientes distinto del que implica `impact_scope`?".
  3. Ampliar el set de calibración con salidas de otras corridas y un segundo anotador.
  4. Exigir κ ≥ 0.6 (SC-004 de la spec 006) antes de usar `triage_rationale_quality/mean` para aceptar cambios.
---
## 3. Análisis Arquitectónico y Metodológico
1. **Elección de Plataforma (`ADR-006`)**: **MLflow 3 autohospedado** fue la única opción que cumplía a la vez las cuatro restricciones del contexto:
   - Licencia Apache 2.0, sin cuentas ni costo.
   - **Un solo contenedor** (`ghcr.io/mlflow/mlflow:v3.18.0` con SQLite en volumen) bajo `profiles: ["eval"]`, coherente con el Compose de ADR-004.
   - SDK unificado (`mlflow.genai.evaluate`, `@scorer`, `make_judge` con `gemini:/`) que mezcla métricas deterministas y juez LLM.
   - Ninguna dependencia nueva, porque `mlflow` ya estaba fijado.

   Las alternativas quedaron descartadas por:
   - **LangSmith**: es el estándar nativo de LangChain, pero el plan gratuito solo existe en la nube (los reportes saldrían a un tercero) y el autohospedaje exige el plan Enterprise de pago sobre Kubernetes.
   - **Arize Phoenix**: también es un solo contenedor, pero está bajo Elastic License 2.0 (no OSI) y su ecosistema está dividido en varios paquetes.
   - **Langfuse**: tiene licencia MIT y una gran UI, pero su despliegue de 6–7 contenedores (ClickHouse, Redis, MinIO…) es desproporcionado para un portátil.

   La frontera hexagonal se protege con Ruff: los `ruff.toml` de `src/domain/`, `src/application/` y `src/adapters/inbound/` declaran `"mlflow"` en `banned-api` (`TID251`), de modo que `uv run ruff check src/` falla si el núcleo importa la librería de evaluación. Toda la suite vive en `evals/` y consume `src/` como cliente, nunca al revés. La prueba del escenario 5 verifica además con un *hash* que la corrida no modifica ningún archivo de `src/`.
2. **Sesgos del *LLM-as-a-Judge***:
   - **Auto-preferencia**: separar `GEMINI_JUDGE_MODEL` (`gemini-3.8-flash`) de `GEMINI_MODEL` (`gemini-3.5-flash-lite`) evita que el mismo modelo califique sus propias salidas y prefiera el estilo y las elecciones que él mismo genera. El juez es además un modelo más capaz que el evaluado. El sesgo no desaparece del todo, porque ambos son de la familia Gemini; mitigarlo del todo exigiría un juez de otro proveedor o la auditoría humana.
   - **Razonamiento antes del veredicto**: `generate_rationale_first=True` obliga al juez a recorrer los criterios antes de emitir `yes`/`no`. Así reduce el anclaje en un veredicto prematuro y el **sesgo de verbosidad**, que es premiar rationales largos o con tono seguro sin verificar su contenido. En esta auditoría no se observó un sesgo de longitud claro: `TRIAGE-01` (corto) recibió `yes` y `TRIAGE-04` (corto) recibió `no`. El error dominante fue la **aplicación inconsistente** de un criterio ambiguo, y el razonamiento previo, aunque lo hace visible, no lo corrige si la rúbrica es ambigua.
   - **Modelo juez por defecto**: el valor por defecto exigido por la spec (`gemini-2.5-flash`) ya no está disponible para cuentas nuevas de Google AI Studio, así que en esta cuenta debe fijarse `GEMINI_JUDGE_MODEL`. Además, la cuota gratuita (20 solicitudes/día por modelo) no alcanza para relanzar ambas suites con juez y calibrar en un mismo día: hacen falta unas 46 llamadas.
   - **El acuerdo simple puede engañar**: cuando casi todos los casos son `yes`, un juez que siempre dijera `yes` lograría un acuerdo alto sin evaluar nada. Por eso se reporta κ, que descuenta el acuerdo esperado por azar. Aquí κ = −0.19 frente a un 50 % de acuerdo simple.
3. **Orden Causal (`ADR-006` → Constitución → Spec Kit `006`)**: primero se aceptó ADR-006. Luego la Constitución pasó a **v1.3.0** (principio VII: evaluación en `evals/`, perfil `eval`, guarda de `db-eval`, *scorers* deterministas + juez parametrizado, pruebas offline y auditoría humana periódica). Solo después se especificó la feature 006.

   **Qué clarificó `/speckit.clarify`**:
   - La forma exacta del golden dataset (`inputs` = `incident_id` + `raw_text`, y cobertura obligatoria P0–P3 y 4 equipos).
   - La **inconsistencia de etiquetas** de `TRIAGE-03`/`TRIAGE-04` (Backend-Core en el requerimiento frente a Data-DBA/Platform-SRE en el corpus histórico); se decidió conservar las del requerimiento.
   - Que el juez **no recibe la verdad de referencia**, para no duplicar las métricas exactas.
   - El comportamiento de `--skip-judge` y el código de salida `2` ante un entorno inseguro.
   - Que `RuleBasedTriageClassifier` recibe `strategy`, no `strategy_name` como decía el requerimiento. Como `src/` no podía modificarse, se usó `strategy="heuristic_baseline"`.

   **Qué verificó el análisis de consistencia (`/speckit.analyze`)**:
   - Correspondencia 1:1 entre los 5 escenarios de `spec.md` y las pruebas `test_bdd_s1`…`s5`.
   - Cumplimiento de los principios I–VII (sin cambios en `src/` y `mlflow` solo en `evals/`).
   - Que el dataset propuesto separaba realmente los clasificadores: el baseline obtiene 6/10 en severidad y 7/10 en equipo, y la prueba lo fija.
   - Que la suite completa podía ejecutarse offline con un almacén MLflow SQLite temporal.
---
## 4. Evidencia de Verificación
### 4.1 Análisis Estático (`uv run ruff check src/ evals/ tests/`) y Suite *Offline* (`uv run pytest -v`)
> 122 PASSED y 1 SKIPPED. La prueba omitida es la integración opcional contra PostgreSQL real (`test_postgres_repository_contra_base_real`), que solo corre si se define `POSTGRES_TEST_URL`; todas las pruebas de los hitos 001–006 pasan, incluidas las de calibración (`test_bdd_s6*`).
```text
$ uv run ruff check src/ evals/ tests/
All checks passed!

$ uv run pytest -v
============================= test session starts =============================
platform win32 -- Python 3.13.5, pytest-9.2.0, pluggy-1.7.0 -- <repo>\.venv\Scripts\python.exe
rootdir: <repo>
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0, langsmith-0.16.2
collecting ... collected 123 items

tests/test_evals_dedup_suite.py::test_golden_dataset_is_balanced_with_exact_input_keys PASSED [  0%]
tests/test_evals_dedup_suite.py::test_predict_fn_receives_exactly_the_four_inputs PASSED [  1%]
tests/test_evals_dedup_suite.py::test_duplicate_decision_exact[outputs0-yes] PASSED [  2%]
tests/test_evals_dedup_suite.py::test_duplicate_decision_exact[outputs1-no] PASSED [  3%]
tests/test_evals_dedup_suite.py::test_duplicate_decision_exact[outputs2-no] PASSED [  4%]
tests/test_evals_dedup_suite.py::test_short_circuit_strategy[langgraph_semantic-langgraph_semantic_agent-yes] PASSED [  4%]
tests/test_evals_dedup_suite.py::test_short_circuit_strategy[langgraph_semantic_agent-langgraph_semantic_agent-yes] PASSED [  5%]
tests/test_evals_dedup_suite.py::test_short_circuit_strategy[semantic_short_circuit-langgraph_semantic_agent-no] PASSED [  6%]
tests/test_evals_dedup_suite.py::test_short_circuit_strategy[semantic_short_circuit-semantic_short_circuit-yes] PASSED [  7%]
tests/test_evals_dedup_suite.py::test_short_circuit_strategy[langgraph_semantic-semantic_short_circuit-no] PASSED [  8%]
tests/test_evals_dedup_suite.py::test_short_circuit_strategy[heuristic_fallback-semantic_short_circuit-no] PASSED [  8%]
tests/test_evals_dedup_suite.py::test_short_circuit_strategy[heuristic-langgraph_semantic_agent-no] PASSED [  9%]
tests/test_evals_dedup_suite.py::test_heuristic_baseline_misses_only_the_paraphrase_without_shared_key PASSED [ 10%]
tests/test_evals_dedup_suite.py::test_rationale_judge_builds_with_reserved_variables_only PASSED [ 11%]
tests/test_evals_inspect.py::test_render_compares_mean_metrics_and_orders_cases_by_incident_id PASSED [ 12%]
tests/test_evals_inspect.py::test_render_handles_empty_experiment PASSED [ 13%]
tests/test_evals_seed_corpus.py::test_resolve_accepts_isolated_eval_database PASSED [ 13%]
tests/test_evals_seed_corpus.py::test_resolve_blocks_unsafe_targets[] PASSED [ 14%]
tests/test_evals_seed_corpus.py::test_resolve_blocks_unsafe_targets[sqlite:///incidentops_eval.db] PASSED [ 15%]
tests/test_evals_seed_corpus.py::test_resolve_blocks_unsafe_targets[postgresql://incidentops:incidentops@localhost:5432/incidentops] PASSED [ 16%]
tests/test_evals_seed_corpus.py::test_resolve_blocks_unsafe_targets[postgresql://incidentops:incidentops@localhost:5433/incidentops] PASSED [ 17%]
tests/test_evals_seed_corpus.py::test_resolve_blocks_unsafe_targets[postgresql://otro:secreto@127.0.0.1:5432/incidentops] PASSED [ 17%]
tests/test_evals_seed_corpus.py::test_resolve_blocks_eval_url_equal_to_database_url PASSED [ 18%]
tests/test_evals_seed_corpus.py::test_seed_eval_corpus_seeds_exactly_the_8_canonical_incidents PASSED [ 19%]
tests/test_evals_seed_corpus.py::test_seed_eval_corpus_is_idempotent_without_semantic_store PASSED [ 20%]
tests/test_spec_001_triage.py::test_bdd_s1_caida_critica_502_en_pasarela_de_pagos_es_p0 PASSED [ 21%]
tests/test_spec_001_triage.py::test_bdd_s2_cuenta_individual_bloqueada_con_hoy_no_es_falso_p0 PASSED [ 21%]
tests/test_spec_001_triage.py::test_bdd_s3_entradas_vacias_o_solo_espacios_son_rechazadas[body0] PASSED [ 22%]
tests/test_spec_001_triage.py::test_bdd_s3_entradas_vacias_o_solo_espacios_son_rechazadas[body1] PASSED [ 23%]
tests/test_spec_001_triage.py::test_bdd_s3_entradas_vacias_o_solo_espacios_son_rechazadas[body2] PASSED [ 24%]
tests/test_spec_001_triage.py::test_bdd_s4_paridad_cli_triage PASSED     [ 25%]
tests/test_spec_001_triage.py::test_bdd_s4b_cli_triage_rechaza_texto_vacio PASSED [ 26%]
tests/test_spec_002_summary.py::test_bdd_s1_resumen_global_excluye_resueltos PASSED [ 26%]
tests/test_spec_002_summary.py::test_bdd_s2_resumen_filtrado_por_componente PASSED [ 27%]
tests/test_spec_002_summary.py::test_bdd_s3_sin_incidentes_activos_devuelve_resumen_vacio PASSED [ 28%]
tests/test_spec_002_summary.py::test_bdd_s4_resumen_equivalente_por_cli PASSED [ 29%]
tests/test_spec_002_summary.py::test_sqlite_repository_cumple_incident_repository_port PASSED [ 30%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_s1_registro_inicial_sin_duplicados PASSED [ 30%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_s2_detecta_duplicado_abierto_e_ignora_resueltos PASSED [ 31%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_s3_auditoria_sla_en_horario_habil PASSED [ 32%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_s4_sla_de_incidente_inexistente_o_referencia_anterior PASSED [ 33%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_s4b_registro_rechaza_campos_vacios PASSED [ 34%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_s5_operacion_equivalente_por_cli PASSED [ 34%]
tests/test_spec_004_runtime_health.py::test_bdd_s1_health_operativo_con_select_1_real PASSED [ 35%]
tests/test_spec_004_runtime_health.py::test_bdd_s1b_health_por_cli PASSED [ 36%]
tests/test_spec_004_runtime_health.py::test_bdd_s2_health_ante_fallo_de_conectividad_responde_503 PASSED [ 37%]
tests/test_spec_004_runtime_health.py::test_bdd_s2b_health_cli_falla_con_postgres_inalcanzable PASSED [ 38%]
tests/test_spec_004_runtime_health.py::test_bdd_s3_seleccion_transparente_por_database_url[postgresql://incidentops:secret@db:5432/incidentops-PostgresIncidentRepository] PASSED [ 39%]
tests/test_spec_004_runtime_health.py::test_bdd_s3_seleccion_transparente_por_database_url[postgres://incidentops:secret@db:5432/incidentops-PostgresIncidentRepository] PASSED [ 39%]
tests/test_spec_004_runtime_health.py::test_bdd_s3_seleccion_transparente_por_database_url[sqlite:///:memory:-SQLiteIncidentRepository] PASSED [ 40%]
tests/test_spec_004_runtime_health.py::test_bdd_s3_seleccion_transparente_por_database_url[-SQLiteIncidentRepository] PASSED [ 41%]
tests/test_spec_004_runtime_health.py::test_bdd_s3b_database_url_no_soportada_falla_explicitamente PASSED [ 42%]
tests/test_spec_004_runtime_health.py::test_bdd_s4_orquestacion_reproducible_en_dos_contenedores PASSED [ 43%]
tests/test_spec_004_runtime_health.py::test_postgres_repository_contra_base_real SKIPPED [ 43%]
tests/test_spec_005_triage_agent.py::test_bdd_s1_triaje_agentico_de_reporte_parafraseado PASSED [ 44%]
tests/test_spec_005_triage_agent.py::test_bdd_s1b_grafo_con_nodos_de_recuperacion_razonamiento_y_fallback PASSED [ 45%]
tests/test_spec_005_triage_agent.py::test_bdd_s2_enriquecimiento_con_incidentes_historicos_similares PASSED [ 46%]
tests/test_spec_005_triage_agent.py::test_bdd_s2b_historial_vacio_o_con_error_no_aborta[falla] PASSED [ 47%]
tests/test_spec_005_triage_agent.py::test_bdd_s2b_historial_vacio_o_con_error_no_aborta[vacio] PASSED [ 47%]
tests/test_spec_005_triage_agent.py::test_bdd_s3_fallback_automatico_ante_fallo_o_ausencia_de_credenciales[sin_clave] PASSED [ 48%]
tests/test_spec_005_triage_agent.py::test_bdd_s3_fallback_automatico_ante_fallo_o_ausencia_de_credenciales[error] PASSED [ 49%]
tests/test_spec_005_triage_agent.py::test_bdd_s3_fallback_automatico_ante_fallo_o_ausencia_de_credenciales[timeout] PASSED [ 50%]
tests/test_spec_005_triage_agent.py::test_bdd_s3_fallback_automatico_ante_fallo_o_ausencia_de_credenciales[severidad_invalida] PASSED [ 51%]
tests/test_spec_005_triage_agent.py::test_bdd_s3_fallback_automatico_ante_fallo_o_ausencia_de_credenciales[equipo_invalido] PASSED [ 52%]
tests/test_spec_005_triage_agent.py::test_bdd_s3b_fabrica_elige_clasificador_segun_credenciales PASSED [ 52%]
tests/test_spec_005_triage_agent.py::test_bdd_s4_rechazo_de_entradas_vacias_antes_del_agente[   -raw_text0] PASSED [ 53%]
tests/test_spec_005_triage_agent.py::test_bdd_s4_rechazo_de_entradas_vacias_antes_del_agente[INC-4-  ] PASSED [ 54%]
tests/test_spec_005_triage_agent.py::test_bdd_s5_paridad_rest_cli_mcp PASSED [ 55%]
tests/test_spec_005_triage_agent.py::test_bdd_s5b_compatibilidad_servicio_sin_clasificador PASSED [ 56%]
tests/test_week3_mcp_and_dedup_agent.py::test_ruff_hexagonal_boundaries_zero_errors PASSED [ 56%]
tests/test_week3_mcp_and_dedup_agent.py::test_langgraph_detects_paraphrased_duplicate PASSED [ 57%]
tests/test_week3_mcp_and_dedup_agent.py::test_langgraph_rejects_semantic_false_positive PASSED [ 58%]
tests/test_week3_mcp_and_dedup_agent.py::test_langgraph_short_circuit_without_candidates_and_llm_fallback PASSED [ 59%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_tools_create_incident_and_search_similar PASSED [ 60%]
tests/test_week4_dedup_evals.py::test_load_seed_corpus_returns_the_8_canonical_incidents_without_reserved_duplicates PASSED [ 60%]
tests/test_week4_dedup_evals.py::test_seed_eval_corpus_with_in_memory_fakes PASSED [ 61%]
tests/test_week4_dedup_evals.py::test_seed_eval_corpus_without_semantic_store_only_persists PASSED [ 62%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_accepts_db_eval PASSED [ 63%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rejects_unsafe_targets[vacia] PASSED [ 64%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rejects_unsafe_targets[espacios] PASSED [ 65%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rejects_unsafe_targets[operativa] PASSED [ 65%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rejects_unsafe_targets[operativa-en-5433] PASSED [ 66%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rejects_unsafe_targets[operativa-otro-host] PASSED [ 67%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rejects_unsafe_targets[no-postgres] PASSED [ 68%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rejects_missing_variable PASSED [ 69%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rejects_same_target_as_database_url PASSED [ 69%]
tests/test_week4_dedup_evals.py::test_golden_dataset_has_8_valid_balanced_cases PASSED [ 70%]
tests/test_week4_dedup_evals.py::test_load_dedup_dataset_shapes_records_for_mlflow PASSED [ 71%]
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact[duplicado-exacto] PASSED [ 72%]
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact[unico-exacto] PASSED [ 73%]
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact[sobra-id] PASSED [ 73%]
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact[falso-positivo] PASSED [ 74%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy[langgraph_semantic-langgraph_semantic_agent-yes] PASSED [ 75%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy[semantic_short_circuit-semantic_short_circuit-yes] PASSED [ 76%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy[heuristic_fallback-langgraph_semantic_agent-no] PASSED [ 77%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy[heuristic_fallback-semantic_short_circuit-no] PASSED [ 78%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy[semantic_short_circuit-langgraph_semantic_agent-no] PASSED [ 78%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy[langgraph_semantic-semantic_short_circuit-no] PASSED [ 79%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy[heuristic-langgraph_semantic_agent-no] PASSED [ 80%]
tests/test_week4_dedup_evals.py::test_build_dedup_rationale_judge_uses_gemini_uri_without_network PASSED [ 81%]
tests/test_week4_dedup_evals.py::test_build_dedup_rationale_judge_reads_env_default PASSED [ 82%]
tests/test_week4_dedup_evals.py::test_render_experiment_markdown_formats_comparison_and_case_details PASSED [ 82%]
tests/test_week4_dedup_evals.py::test_render_experiment_markdown_handles_empty_experiment PASSED [ 83%]
tests/test_week4_triage_evals.py::test_bdd_s1_golden_dataset_de_10_casos_con_cobertura_completa PASSED [ 84%]
tests/test_week4_triage_evals.py::test_bdd_s1b_carga_rechaza_inputs_con_llaves_inesperadas PASSED [ 85%]
tests/test_week4_triage_evals.py::test_bdd_s2_severity_y_team_exact_match[acierto-total] PASSED [ 86%]
tests/test_week4_triage_evals.py::test_bdd_s2_severity_y_team_exact_match[fallo-total] PASSED [ 86%]
tests/test_week4_triage_evals.py::test_bdd_s2_severity_y_team_exact_match[solo-severidad] PASSED [ 87%]
tests/test_week4_triage_evals.py::test_bdd_s2_severity_y_team_exact_match[salida-vacia] PASSED [ 88%]
tests/test_week4_triage_evals.py::test_bdd_s3_domain_contract_and_strategy[agente-valido] PASSED [ 89%]
tests/test_week4_triage_evals.py::test_bdd_s3_domain_contract_and_strategy[severidad-invalida] PASSED [ 90%]
tests/test_week4_triage_evals.py::test_bdd_s3_domain_contract_and_strategy[equipo-invalido] PASSED [ 91%]
tests/test_week4_triage_evals.py::test_bdd_s3_domain_contract_and_strategy[fallback-silencioso] PASSED [ 91%]
tests/test_week4_triage_evals.py::test_bdd_s3_domain_contract_and_strategy[baseline] PASSED [ 92%]
tests/test_week4_triage_evals.py::test_bdd_s3_domain_contract_and_strategy[sin-strategy] PASSED [ 93%]
tests/test_week4_triage_evals.py::test_bdd_s4_juez_triage_rationale_quality_respeta_gemini_judge_model PASSED [ 94%]
tests/test_week4_triage_evals.py::test_bdd_s5_dos_corridas_nombradas_en_mlflow_sin_modificar_src PASSED [ 95%]
tests/test_week4_triage_evals.py::test_bdd_s5b_entorno_invalido_termina_con_codigo_2_sin_corridas[sin-gemini-api-key] PASSED [ 95%]
tests/test_week4_triage_evals.py::test_bdd_s5b_entorno_invalido_termina_con_codigo_2_sin_corridas[apunta-a-la-bd-operativa] PASSED [ 96%]
tests/test_week4_triage_evals.py::test_bdd_s6_matriz_de_confusion_y_kappa_de_cohen PASSED [ 97%]
tests/test_week4_triage_evals.py::test_bdd_s6b_set_de_calibracion_congela_las_salidas_auditadas PASSED [ 98%]
tests/test_week4_triage_evals.py::test_bdd_s6c_calibracion_registra_metricas_en_mlflow_sin_red PASSED [ 99%]
tests/test_week4_triage_evals.py::test_bdd_s6d_calibracion_aborta_si_el_juez_no_emite_veredicto PASSED [100%]

============================== warnings summary ===============================
tests/test_evals_dedup_suite.py::test_duplicate_decision_exact[outputs0-yes]
  <repo>\.venv\Lib\site-packages\mlflow\store\tracking\sqlalchemy_store.py:356: SADeprecationWarning: The ``noload`` loader strategy is deprecated and will be removed in a future release.  This option produces incorrect results by returning ``None`` for related items. (deprecated since: 2.1)
    sqlalchemy.orm.configure_mappers()

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
================= 122 passed, 1 skipped, 1 warning in 17.27s ==================
```
### 4.2 Salidas de Consola de las Corridas en MLflow (`run_dedup_eval` y `run_triage_eval`)
> La salida de consola original de las corridas de los días 2026-12-05 y 2026-12-06 no quedó guardada. Los resúmenes siguientes se regeneraron con el mismo formato desde las métricas almacenadas en MLflow (API de `http://localhost:5000`, corrida más reciente de cada `run_name`). La fila del juez (†) se calculó desde los veredictos de cada traza, porque MLflow no la registró como métrica.
```text
=== Resumen comparativo (incidentops-dedup-evals) ===
métrica                             dedup_heuristic_baseline       dedup_langgraph_agent
dedup_rationale_groundedness/mean †                    0.000                       1.000
duplicate_decision_exact/mean                          0.875                       1.000
short_circuit_strategy/mean                            0.000                       0.750

=== Resumen comparativo (incidentops-triage-evals) ===
métrica                                triage_rules_baseline    triage_langgraph_agent
domain_contract_and_strategy/mean                      0.000                     1.000
severity_exact_match/mean                              0.600                     1.000
team_exact_match/mean                                  0.700                     0.800
triage_rationale_quality/mean †                        0.200                     0.600
```
Calibración de la rúbrica v2 (`uv run --env-file .env python -m evals.calibrate_triage_judge --rubric v2` con `GEMINI_JUDGE_MODEL=gemini-3.6-flash`, corrida `triage_judge_calibration_v2`, experimento `incidentops-triage-judge-calibration`):
```text
WARNING mlflow.genai.evaluation.harness: Some scorer invocations failed during evaluation. Failure summary: 'triage_rationale_quality': 2/10 failed.
Calibración incompleta: El juez no emitió veredicto en 2/10 casos (TRIAGE-08, TRIAGE-10); revise los errores en las trazas (cuota, red o credenciales) y repita la calibración.
  -> causa: "Scorer 'triage_rationale_quality' timed out after 300 seconds."
Invocación directa del mismo juez v2 sobre los 2 casos que faltaban:
TRIAGE-08 humano yes juez no (59s)
TRIAGE-10 humano no juez no (77s)
Total v2: TP=6 TN=1 FP=1 FN=2 | acuerdo=70% | p_e=0.62 | kappa=0.21
```
> Las tablas de la sección 1 vienen de las corridas que hice antes de corregir el registro de la media del juez y las trazas. Esas correcciones no cambian ningún resultado de los scorers deterministas, y los valores del juez los calculé desde sus veredictos (†). Decidí no relanzar las suites ni calibrar `--rubric v1` con `gemini-3.6-flash` para no consumir más cuota de Gemini. Queda como seguimiento: con las correcciones, una corrida nueva registrará directamente `<juez>/mean` y mostrará `predict_fn` como raíz de cada traza.

Verificado en `http://localhost:5000`:
- Los experimentos `incidentops-dedup-evals` (id 1) e `incidentops-triage-evals` (id 2) contienen las corridas nombradas esperadas.
- Los parámetros registrados coinciden con la configuración: `judge_enabled=True`, `judge_model=gemini-3.8-flash`, `chat_model=gemini-3.5-flash-lite` y `embedding_model=gemini-embedding-001` en las corridas de los agentes.
- Cada una de las 10 (u 8) trazas evaluadas tiene los `Feedback` de los 3 *scorers* deterministas y del juez (con su razonamiento), además de las `expectations` del golden dataset.
- Como se describe en la sección 1, en las corridas de los agentes la traza asociada es la del SDK `google-genai` y no la de `predict_fn`.
