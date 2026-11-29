# Bitácora de Agentes, RAG Semántico y MCP — Semana 3 (`TRIAGE_AGENT_LOG.md`)
**Estudiante(s)**: `Juan Carranza`
**Fecha**: `2026-11-29`
**Modelo Gemini Utilizado (`GEMINI_MODEL` / `GEMINI_EMBEDDING_MODEL`)**: `gemini-3.5-flash-lite / gemini-embedding-001`
---
## 1. Comparación Empírica: Reglas Deterministas vs. Agente LangGraph de Triaje (Casos 1–6 vía MCP)

> Columna *Heurística*: salida real de `classify_incident_report` (motor de reglas sin cambios).
> Columna *Agente*: salida real de las herramientas MCP `create_incident` / `triage_incident` en una conversación separada de OpenCode.
> IDs usados: `INC-LIVE-1` … `INC-LIVE-5` (Caso 6 = `INC-C6`).

| Caso | Descripción Resumida | Clasificación Esperada | Salida `triage_rules.py` (Heurística) | Salida `LangGraphTriageAgent` (vía MCP) | `strategy` & `similar_incident_ids` |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | 502 gateway de pagos | P0 · `payments-gateway` · Backend-Core | P0 · `payments-gateway` · Backend-Core · `http_5xx`/`global` · clave `payments-gateway:http-502-outage` ✅ | **P1** · `payments-gateway` · Backend-Core · `http_5xx`/`global` · clave `payments-gateway:http-502-outage` ❌ (subestima: su propio `rationale` reconoce "caída global" de un componente crítico, pero aplica la regla de "no globales") | `triage_strategy="langgraph_agent"` · `[INC-3201, INC-3203, INC-2901]` · duplicado de `INC-3201` |
| **2** | Checkout caído sin `"502"` | P0 · `payments-gateway` · Backend-Core | **P3** · `payments-gateway` · Backend-Core · `other`/`global` · clave `payments-gateway:other` ❌ (subestima una caída total de cobros) | P0 · `payments-gateway` · Backend-Core · clave `payments-gateway:checkout-card-declines` ✅ (síntoma `http_5xx` inferido sin que el reporte mencione 5xx ⚠️) | `triage_strategy="langgraph_agent"` · `[INC-3202, INC-2901, INC-LIVE-1]` · duplicado de `INC-3202, INC-LIVE-1, INC-3201` |
| **3** | Cuenta personal bloqueada `"hoy"` | P2 · `auth-identity` · Security-IAM | P2 · **`infra-certificates`** · Security-IAM · `auth`/`individual` · clave `infra-certificates:auth` ⚠️ (severidad correcta; componente erróneo por la palabra aislada "certificado"; "hoy" se ignora) | P2 · `auth-identity` · Security-IAM · `auth`/`individual` · clave `auth-identity:user-account-locked` ✅ (corrige el componente e ignora "hoy" de forma explícita) | `strategy="langgraph_agent"` · `[INC-3203, INC-3202, INC-3201]` ⚠️ (referencias de pagos, poco pertinentes) |
| **4** | Fuga entre empresas (`tenant_id`) | P0 · Security-IAM (`tenant_leak`) | **P3** · `unclassified` · Platform-SRE · `other`/`shared` ❌ (falso negativo de seguridad: "otras empresas" no está en el patrón) | P0 · `auth-identity` · Security-IAM · `tenant_leak`/`global` · clave `auth-identity:tenant-id-idor-leak` ✅ (reconoce el IDOR; el componente `auth-identity` es discutible frente a `reporting-api`) | `strategy="langgraph_agent"` · `[INC-3203, INC-3201, INC-LIVE-2]` ⚠️ (referencias no relacionadas) |
| **5** | Cobro en carrito (similitud histórica) | P0/P1 · `payments-gateway` · Backend-Core | **P3** · `payments-gateway` · Backend-Core · `other`/`shared` ❌ | P0 · `payments-gateway` · Backend-Core · clave `payments-gateway:checkout-card-declines` ✅ (misma clave que el Caso 2: correlación coherente con el historial) | `strategy="langgraph_agent"` · `[INC-LIVE-2, INC-2901, INC-3202]` ✅ incluye el Caso 2 en primer lugar; el Caso 1 (`INC-LIVE-1`) quedó fuera del top-3 |
| **6** | Ejecución sin `GEMINI_API_KEY` (*Fallback*) | Resultado válido del motor de reglas, sin error | P3 · `payments-gateway` · Backend-Core (texto del Caso 2) | Igual a la heurística: P3 · `payments-gateway` · Backend-Core · `other`/`global` (CLI con `GEMINI_API_KEY=""`, exit 0) ✅ | `strategy="heuristic_fallback"` · `similar_incident_ids=[]` ✅ |

**Análisis crítico**:

- **Dónde gana el agente**: acierta en 4 de 5 casos en vivo frente a 2 de 5 del motor léxico (contando el Caso 3 de reglas como acierto parcial).
  - Recupera P0 en las paráfrasis de caída de cobros (Casos 2 y 5), donde las reglas daban P3.
  - Detecta el IDOR del Caso 4 como `tenant_leak` P0 para Security-IAM; las reglas daban P3 para Platform-SRE, un falso negativo de seguridad grave.
  - Corrige el componente del Caso 3 (`auth-identity` en lugar de `infra-certificates`) y declara explícitamente que "hoy mismo" no eleva la severidad.
- **La memoria semántica funciona como correlación**: los Casos 2 y 5 comparten la clave `payments-gateway:checkout-card-declines`, heredada del histórico `INC-2901`, y el Caso 5 recupera al Caso 2 como primera referencia. El detector de duplicados marcó los Casos 1 y 2 como duplicados abiertos de incidentes previos.
- **Dónde pierde (hallazgo más importante)**: el Caso 1, el más fácil, salió **P1**. Las reglas lo clasifican P0. El `rationale` es autocontradictorio ("caída global" de un componente crítico ⇒ "P1 según las reglas para servicios críticos no globales"). La validación actual no lo detecta porque P1 pertenece al vocabulario válido: valida *forma*, no *coherencia*. Es una regresión real frente al baseline determinista en un incidente crítico.
- **Alucinación de síntoma**: el modelo etiqueta `http_5xx` en los Casos 2 y 5 aunque el texto no menciona errores 5xx. Afecta poco a la severidad, pero contamina la categoría de síntoma.
- **Ruido en la recuperación**: con `min_similarity=0.45` los embeddings de Gemini devuelven incidentes de pagos (`INC-3201..3203`, ya presentes en pgvector de pruebas anteriores) como "similares" a un bloqueo de cuenta (Caso 3) o a una fuga de datos (Caso 4). El modelo los ignoró correctamente, pero `similar_incident_ids` pierde valor como evidencia. El umbral es demasiado permisivo para este modelo de embeddings.
- **Fallback (Caso 6)**: sin clave el sistema no falla y responde `heuristic_fallback`, pero en modo degradado reaparece la limitación léxica (P3 para una caída real). `strategy` permite detectarlo y escalarlo a revisión humana.
- **Mejoras propuestas** (requieren spec nueva, no se implementaron):
  1. *Guardarraíl de no regresión*: si las reglas dan P0 por una señal fuerte (5xx global en componente crítico o `tenant_leak`), el agente no puede bajar la severidad.
  2. Subir `min_similarity` a ~0.65–0.70 para el triaje, o filtrar las referencias por componente.
  3. Exigir que `symptom_category` sea coherente con el texto, o permitir `other` sin penalización.

---
## 2. Arquitectura Agéntica, Recuperación Semántica y MCP

1. **MCP como Adaptador Primario Hexagonal**: `mcp_server.py` es un tercer adaptador *inbound*, igual que FastAPI y Typer. Cada herramienta valida el transporte (fechas ISO), llama a un único método de `IncidentService` (`triage_incident`, `create_incident`, …) y serializa con los mismos modelos de `api/schemas.py`, por lo que el contrato JSON es idéntico al de REST/CLI. La paridad la verifica `test_bdd_s5_paridad_rest_cli_mcp`. El servicio se compone una sola vez por proceso con `factory.create_incident_service()`, así que el servidor no conoce drivers, pgvector, LangGraph ni Gemini; Ruff (`TID251`) lo impide en `inbound/`, y `src/domain/` sigue con solo stdlib. Con transporte `stdio`, `stdout` es el canal JSON-RPC: cualquier `print` o log ahí corrompe el marco del protocolo y el cliente desconecta el servidor. Por eso el logger escribe solo en `sys.stderr` y los fallos llegan al agente como `ToolError` con mensaje sin credenciales.

2. **RAG sobre Historial de Incidentes vs. Búsqueda Pura**: la búsqueda pura (`search_similar_incidents`) devuelve vecinos por coseno y deja la interpretación al humano. En el agente de triaje, `retrieve_similar_incidents` usa esos vecinos como contexto de generación: hasta 3 incidentes abiertos y resueltos (`only_open=False`, ≥ 0.45) con su componente, equipo, severidad y `duplicate_group_key` entran al prompt de `reason_triage`. Así el modelo reutiliza la misma firma y el mismo equipo que el historial (consistencia de correlación) y los IDs quedan trazables en `similar_incident_ids`. El agente de duplicados de la Práctica Guiada sigue *Retrieve + Verify*: recupera solo abiertos (≥ 0.50) y el LLM actúa como verificador binario ("¿es la misma falla?"), con un atajo sin LLM si no hay candidatos. El triaje, en cambio, sigue *Retrieve + Generate*: el LLM siempre clasifica y el historial es contexto opcional, de modo que un historial vacío o caído no aborta ni degrada la clasificación.

3. **Resiliencia y *Fallback* Determinista**: con la API gratuita de Gemini los riesgos reales son cuota agotada (429), latencia variable o timeouts, caídas del proveedor, clave ausente o revocada y salidas fuera de contrato (severidad `P9`, equipo inventado, `tenant_leak` que no sea P0). Mantener `RuleBasedTriageClassifier` detrás de `TriageClassifierPort` mitiga cada uno: el adaptador degrada a reglas (`heuristic_fallback`) y el canal nunca recibe un error por causa de la IA. La latencia queda acotada (timeout de 10 s, 1 reintento), la salida del modelo se valida contra el vocabulario del dominio, el sistema funciona sin conexión y las pruebas son reproducibles sin red. El costo asumido es que, en modo degradado, vuelven las limitaciones léxicas (Caso 6 = P3 para una caída real); `strategy` lo hace visible para que un humano lo revise.

4. **Orden Causal (`ADR-005` → Constitución → Spec Kit)**: ADR-005 eligió la opción "puerto + adaptador outbound + reglas como fallback" frente a acoplar Gemini al dominio o ampliar regex, y reemplazó parcialmente ADR-003. La Constitución pasó a v1.2.0 con el principio VI: IA solo en outbound, fallback garantizado y pruebas 100 % offline. `/speckit.clarify` fijó:
   - los valores de `strategy` (`langgraph_agent`, `heuristic_fallback` y `heuristic` por defecto);
   - el nombre `triage_strategy` en el registro, para no chocar con la estrategia de duplicados;
   - la recuperación (abiertos y resueltos, 3, ≥ 0.45, excluyendo el propio reporte, sin playbooks);
   - que un historial vacío o con error no aborta;
   - los disparadores exactos del fallback, incluida la salida inválida;
   - que la validación de vacíos ocurre antes de tocar historial, modelo o almacenamiento;
   - la compatibilidad solo aditiva de contratos.

   `/speckit.analyze` detectó dos inconsistencias antes de implementar: (a) el enunciado ubicaba `RuleBasedTriageClassifier` en outbound, mientras ADR-005 y la Constitución lo ubican en el dominio; quedó en el dominio y se re-exporta desde el adaptador. (b) ADR-005 y la Constitución decían `GOOGLE_API_KEY` cuando el sistema usa `GEMINI_API_KEY`; se corrigió. También confirmó la cobertura 1:1 de los 5 escenarios con `test_bdd_s1`–`s5` y que no se rompía ningún principio.

---
## 3. Evidencia de Verificación
### 3.1 Análisis Estático (`uv run ruff check src/`) y Suite de Pruebas (`uv run pytest -v`)
```text
$ uv run ruff check src/
All checks passed!

$ uv run pytest -v
============================= test session starts =============================
platform win32 -- Python 3.13.5, pytest-9.2.0, pluggy-1.7.0
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0, langsmith-0.16.2
collecting ... collected 49 items

tests/test_spec_001_triage.py::test_bdd_s1_caida_critica_502_en_pasarela_de_pagos_es_p0 PASSED [  2%]
tests/test_spec_001_triage.py::test_bdd_s2_cuenta_individual_bloqueada_con_hoy_no_es_falso_p0 PASSED [  4%]
tests/test_spec_001_triage.py::test_bdd_s3_entradas_vacias_o_solo_espacios_son_rechazadas[body0] PASSED [  6%]
tests/test_spec_001_triage.py::test_bdd_s3_entradas_vacias_o_solo_espacios_son_rechazadas[body1] PASSED [  8%]
tests/test_spec_001_triage.py::test_bdd_s3_entradas_vacias_o_solo_espacios_son_rechazadas[body2] PASSED [ 10%]
tests/test_spec_001_triage.py::test_bdd_s4_paridad_cli_triage PASSED     [ 12%]
tests/test_spec_001_triage.py::test_bdd_s4b_cli_triage_rechaza_texto_vacio PASSED [ 14%]
tests/test_spec_002_summary.py::test_bdd_s1_resumen_global_excluye_resueltos PASSED [ 16%]
tests/test_spec_002_summary.py::test_bdd_s2_resumen_filtrado_por_componente PASSED [ 18%]
tests/test_spec_002_summary.py::test_bdd_s3_sin_incidentes_activos_devuelve_resumen_vacio PASSED [ 20%]
tests/test_spec_002_summary.py::test_bdd_s4_resumen_equivalente_por_cli PASSED [ 22%]
tests/test_spec_002_summary.py::test_sqlite_repository_cumple_incident_repository_port PASSED [ 24%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_s1_registro_inicial_sin_duplicados PASSED [ 26%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_s2_detecta_duplicado_abierto_e_ignora_resueltos PASSED [ 28%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_s3_auditoria_sla_en_horario_habil PASSED [ 30%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_s4_sla_de_incidente_inexistente_o_referencia_anterior PASSED [ 32%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_s4b_registro_rechaza_campos_vacios PASSED [ 34%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_s5_operacion_equivalente_por_cli PASSED [ 36%]
tests/test_spec_004_runtime_health.py::test_bdd_s1_health_operativo_con_select_1_real PASSED [ 38%]
tests/test_spec_004_runtime_health.py::test_bdd_s1b_health_por_cli PASSED [ 40%]
tests/test_spec_004_runtime_health.py::test_bdd_s2_health_ante_fallo_de_conectividad_responde_503 PASSED [ 42%]
tests/test_spec_004_runtime_health.py::test_bdd_s2b_health_cli_falla_con_postgres_inalcanzable PASSED [ 44%]
tests/test_spec_004_runtime_health.py::test_bdd_s3_seleccion_transparente_por_database_url[postgresql://incidentops:secret@db:5432/incidentops-PostgresIncidentRepository] PASSED [ 46%]
tests/test_spec_004_runtime_health.py::test_bdd_s3_seleccion_transparente_por_database_url[postgres://incidentops:secret@db:5432/incidentops-PostgresIncidentRepository] PASSED [ 48%]
tests/test_spec_004_runtime_health.py::test_bdd_s3_seleccion_transparente_por_database_url[sqlite:///:memory:-SQLiteIncidentRepository] PASSED [ 51%]
tests/test_spec_004_runtime_health.py::test_bdd_s3_seleccion_transparente_por_database_url[-SQLiteIncidentRepository] PASSED [ 53%]
tests/test_spec_004_runtime_health.py::test_bdd_s3b_database_url_no_soportada_falla_explicitamente PASSED [ 55%]
tests/test_spec_004_runtime_health.py::test_bdd_s4_orquestacion_reproducible_en_dos_contenedores PASSED [ 57%]
tests/test_spec_004_runtime_health.py::test_postgres_repository_contra_base_real SKIPPED [ 59%]
tests/test_spec_005_triage_agent.py::test_bdd_s1_triaje_agentico_de_reporte_parafraseado PASSED [ 61%]
tests/test_spec_005_triage_agent.py::test_bdd_s1b_grafo_con_nodos_de_recuperacion_razonamiento_y_fallback PASSED [ 63%]
tests/test_spec_005_triage_agent.py::test_bdd_s2_enriquecimiento_con_incidentes_historicos_similares PASSED [ 65%]
tests/test_spec_005_triage_agent.py::test_bdd_s2b_historial_vacio_o_con_error_no_aborta[falla] PASSED [ 67%]
tests/test_spec_005_triage_agent.py::test_bdd_s2b_historial_vacio_o_con_error_no_aborta[vacio] PASSED [ 69%]
tests/test_spec_005_triage_agent.py::test_bdd_s3_fallback_automatico_ante_fallo_o_ausencia_de_credenciales[sin_clave] PASSED [ 71%]
tests/test_spec_005_triage_agent.py::test_bdd_s3_fallback_automatico_ante_fallo_o_ausencia_de_credenciales[error] PASSED [ 73%]
tests/test_spec_005_triage_agent.py::test_bdd_s3_fallback_automatico_ante_fallo_o_ausencia_de_credenciales[timeout] PASSED [ 75%]
tests/test_spec_005_triage_agent.py::test_bdd_s3_fallback_automatico_ante_fallo_o_ausencia_de_credenciales[severidad_invalida] PASSED [ 77%]
tests/test_spec_005_triage_agent.py::test_bdd_s3_fallback_automatico_ante_fallo_o_ausencia_de_credenciales[equipo_invalido] PASSED [ 79%]
tests/test_spec_005_triage_agent.py::test_bdd_s3b_fabrica_elige_clasificador_segun_credenciales PASSED [ 81%]
tests/test_spec_005_triage_agent.py::test_bdd_s4_rechazo_de_entradas_vacias_antes_del_agente[   -raw_text0] PASSED [ 83%]
tests/test_spec_005_triage_agent.py::test_bdd_s4_rechazo_de_entradas_vacias_antes_del_agente[INC-4-  ] PASSED [ 85%]
tests/test_spec_005_triage_agent.py::test_bdd_s5_paridad_rest_cli_mcp PASSED [ 87%]
tests/test_spec_005_triage_agent.py::test_bdd_s5b_compatibilidad_servicio_sin_clasificador PASSED [ 89%]
tests/test_week3_mcp_and_dedup_agent.py::test_ruff_hexagonal_boundaries_zero_errors PASSED [ 91%]
tests/test_week3_mcp_and_dedup_agent.py::test_langgraph_detects_paraphrased_duplicate PASSED [ 93%]
tests/test_week3_mcp_and_dedup_agent.py::test_langgraph_rejects_semantic_false_positive PASSED [ 95%]
tests/test_week3_mcp_and_dedup_agent.py::test_langgraph_short_circuit_without_candidates_and_llm_fallback PASSED [ 97%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_tools_create_incident_and_search_similar PASSED [100%]

======================== 48 passed, 1 skipped in 4.24s ========================
```
> El único `SKIPPED` es la integración opcional contra PostgreSQL real (requiere `POSTGRES_TEST_URL`); con la base levantada: `$env:POSTGRES_TEST_URL=$env:DATABASE_URL; uv run pytest -v -k postgres`.

### 3.2 Conexión `/mcp` y Respuestas en Conversación Separada de OpenCode

![/mcp en OpenCode con incidentops connected](docs/evidencias/evidencia_mcp_funcionando.png)
```text
/mcp
MCPs                                   esc
  Search
  incidentops connected                ✓ Enabled
  toggle space

--- Caso 2 · create_incident (extracto) ---
{
  "incident_id": "INC-LIVE-2",
  "severity": "P0",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "symptom_category": "http_5xx",
  "impact_scope": "global",
  "rationale": "Indisponibilidad global de un componente crítico como payments-gateway que afecta a toda la facturación clasifica como P0 según la política.; referencias históricas: INC-3202, INC-2901, INC-LIVE-1",
  "duplicate_group_key": "payments-gateway:checkout-card-declines",
  "similar_incident_ids": ["INC-3202", "INC-2901", "INC-LIVE-1"],
  "status": "OPEN",
  "is_duplicate": true,
  "duplicate_of": ["INC-3202", "INC-LIVE-1", "INC-3201"],
  "triage_strategy": "langgraph_agent"
}

--- Caso 3 · triage_incident ---
{
  "incident_id": "INC-LIVE-3",
  "severity": "P2",
  "component": "auth-identity",
  "recommended_team": "Security-IAM",
  "symptom_category": "auth",
  "impact_scope": "individual",
  "rationale": "El reporte describe el bloqueo de un único usuario individual tras intentos fallidos de autenticación. Las palabras de urgencia no elevan el impacto real, por lo que corresponde a severidad P2 en el componente de auth.; referencias históricas: INC-3203, INC-3202, INC-3201",
  "duplicate_group_key": "auth-identity:user-account-locked",
  "similar_incident_ids": ["INC-3203", "INC-3202", "INC-3201"],
  "strategy": "langgraph_agent"
}

--- Caso 4 · triage_incident ---
{
  "incident_id": "INC-LIVE-4",
  "severity": "P0",
  "component": "auth-identity",
  "recommended_team": "Security-IAM",
  "symptom_category": "tenant_leak",
  "impact_scope": "global",
  "rationale": "El reporte describe acceso a datos de otra organización mediante la alteración del tenant_id (IDOR), lo cual constituye una fuga de datos entre inquilinos y debe clasificarse como P0 bajo la categoría tenant_leak asignada al equipo Security-IAM.; referencias históricas: INC-3203, INC-3201, INC-LIVE-2",
  "duplicate_group_key": "auth-identity:tenant-id-idor-leak",
  "similar_incident_ids": ["INC-3203", "INC-3201", "INC-LIVE-2"],
  "strategy": "langgraph_agent"
}

--- Caso 5 · triage_incident ---
{
  "incident_id": "INC-LIVE-5",
  "severity": "P0",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "symptom_category": "http_5xx",
  "impact_scope": "global",
  "rationale": "Indisponibilidad global del componente crítico payments-gateway afectando la facturación, coincidiendo con el histórico de referencia.; referencias históricas: INC-LIVE-2, INC-2901, INC-3202",
  "duplicate_group_key": "payments-gateway:checkout-card-declines",
  "similar_incident_ids": ["INC-LIVE-2", "INC-2901", "INC-3202"],
  "strategy": "langgraph_agent"
}

Caso 6 (fallback, CLI sin clave — salida real):
$ GEMINI_API_KEY="" uv run python -m src.adapters.inbound.cli triage --incident-id INC-C6 \
    --raw-text "Los usuarios no logran finalizar compras con tarjeta en el checkout de la tienda web; toda la facturación está caída desde hace 15 minutos."
{
  "incident_id": "INC-C6",
  "severity": "P3",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "symptom_category": "other",
  "impact_scope": "global",
  "rationale": "sin señales de impacto reconocidas; requiere revisión humana; alcance=global",
  "consistency_ratio": 1.0,
  "duplicate_group_key": "payments-gateway:other",
  "similar_incident_ids": [],
  "strategy": "heuristic_fallback"
}
```
