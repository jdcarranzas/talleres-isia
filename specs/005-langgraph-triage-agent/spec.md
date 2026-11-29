# Feature Specification: Triaje agéntico con respaldo determinista

**Feature Branch**: `005-langgraph-triage-agent`

**Created**: 2026-11-29

**Status**: Implemented

**Input**: User description: "Cuando llegue un reporte de incidente (ya sea para triaje directo o para registro completo), queremos que el sistema entienda el problema real incluso si no usa palabras clave literales, consulte incidentes pasados parecidos como referencia de contexto y nunca deje de responder aunque falle el servicio de IA." (Respaldado por ADR-005 y Constitución v1.2.0.)

## Clarifications

### Session 2026-11-29

- Q: ¿Qué campos nuevos devuelve la clasificación? → A: `strategy` (texto) y `similar_incident_ids` (lista, máximo 3). Valores de `strategy`: `"langgraph_agent"` si clasificó el agente, `"heuristic_fallback"` si respondió el motor de reglas por degradación o por falta de credenciales, y `"heuristic"` (valor por defecto) cuando el servicio se usa sin clasificador configurado, como en las Semanas 1–2.
- Q: ¿Cómo se llaman en el registro de incidentes? → A: `triage_strategy` y `similar_incident_ids`, para no confundirlos con la estrategia de detección de duplicados.
- Q: ¿Se rompe algún contrato previo? → A: No. Los campos nuevos son aditivos y todos los campos de las Semanas 2 y 3 conservan nombre, tipo y significado; las pruebas existentes siguen pasando sin cambios.
- Q: ¿Dónde se buscan los incidentes parecidos? → A: Solo en el historial de incidentes registrados, abiertos **y** resueltos, hasta 3 resultados con similitud ≥ 0.45 y excluyendo el propio reporte. Sin playbooks ni runbooks externos.
- Q: ¿Para qué se usan los incidentes parecidos? → A: Como contexto para que componente, equipo y clave de correlación sean coherentes con el historial; sus identificadores se devuelven en `similar_incident_ids`.
- Q: ¿Qué pasa si la búsqueda de parecidos está vacía o falla? → A: La clasificación continúa con el texto del reporte; no se aborta ni se degrada por ese motivo (`similar_incident_ids` vacío).
- Q: ¿Cuándo se degrada al motor de reglas? → A: Si falta `GEMINI_API_KEY`, si el modelo devuelve error o agota el tiempo de espera, o si propone valores fuera del vocabulario válido (severidad P0–P3, equipos, componentes, síntomas y alcances conocidos, o una fuga entre organizaciones que no sea P0 de `Security-IAM`). Se responde `strategy="heuristic_fallback"` con un resultado válido, sin error para el cliente.
- Q: ¿Se validan las entradas antes de clasificar? → A: Sí. `incident_id` o `raw_text` vacíos o solo espacios se rechazan antes de consultar el historial o el modelo: `422` en REST, código `1` en CLI y error controlado de herramienta en MCP.
- Q: ¿Qué canales exponen los campos? → A: REST (`POST /api/v1/incidents/triage`, `POST /api/v1/incidents`), CLI (`triage`, `create`) y MCP (`triage_incident`, `create_incident`), todos con el mismo caso de uso.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Entender reportes sin palabras clave literales (Priority: P1) 🎯 MVP

Operaciones recibe reportes redactados por clientes que describen el impacto sin códigos técnicos y necesita la severidad correcta para no subestimar caídas críticas.

**Independent Test**: Un reporte parafraseado de caída de cobros sale como P0 por el agente, aunque el motor de reglas lo deja en P3.

**Acceptance Scenarios**:

1. **Given** el reporte "Desde las 9:00 el checkout rechaza todas las compras con tarjeta; no ingresa ningún cobro en la tienda." (sin "502" ni "urgente") y el servicio de IA disponible, **When** soporte solicita el triaje, **Then** el resultado es `P0`, componente `payments-gateway`, equipo `Backend-Core` y `strategy="langgraph_agent"`.

### User Story 2 - Usar el historial como referencia (Priority: P1)

Operaciones quiere que la clasificación sea coherente con incidentes ya vividos y saber cuáles se consultaron.

**Independent Test**: Con incidentes parecidos ya registrados (abiertos o resueltos), sus identificadores aparecen en `similar_incident_ids`.

**Acceptance Scenarios**:

2. **Given** un incidente resuelto `INC-2901` "Checkout rechaza tarjetas" del componente `payments-gateway`, **When** llega un reporte parecido para triaje, **Then** se consulta el historial antes de clasificar, `similar_incident_ids` contiene `INC-2901` (máximo 3 identificadores) y el componente y el equipo devueltos coinciden con los del historial; **and given** que la consulta del historial falla o está vacía, **then** la clasificación continúa con `similar_incident_ids` vacío.

### User Story 3 - Nunca dejar de responder (Priority: P1)

Soporte necesita una clasificación válida aunque el servicio de IA esté caído, sin cuota o sin credenciales.

**Independent Test**: Sin credenciales, con error o con respuesta inválida del modelo, la respuesta es la del motor de reglas.

**Acceptance Scenarios**:

3. **Given** que falta `GEMINI_API_KEY`, o que el modelo responde con error o tiempo agotado, o que propone una severidad o un equipo inexistente, **When** soporte solicita el triaje del reporte de pasarela "HTTP 502 Bad Gateway en todas las transacciones", **Then** se obtiene una clasificación válida idéntica a la del motor de reglas (`P0`, `payments-gateway`, `Backend-Core`) con `strategy="heuristic_fallback"` y sin error para el cliente.

### User Story 4 - Rechazar entradas vacías (Priority: P2)

**Acceptance Scenarios**:

4. **Given** un `incident_id` o `raw_text` vacío o solo espacios, **When** se solicita el triaje o el registro por REST, CLI o MCP, **Then** se rechaza (`422`, código `1`, error de herramienta) sin consultar el historial, el servicio de IA ni el almacenamiento.

### User Story 5 - Paridad entre canales (Priority: P1)

**Acceptance Scenarios**:

5. **Given** el mismo servicio de triaje agéntico, **When** se clasifica el mismo reporte por `POST /api/v1/incidents/triage`, CLI `triage` y MCP `triage_incident`, y se registra por `POST /api/v1/incidents`, CLI `create` y MCP `create_incident`, **Then** los tres canales devuelven la misma clasificación, `strategy`/`triage_strategy` y `similar_incident_ids`.

### Edge Cases

- El modelo devuelve una firma de síntoma mal formada → se descarta la firma y la clave usa la categoría del síntoma.
- El historial devuelve identificadores repetidos o más de 3 → se deduplican y se recortan a 3.
- El historial contiene al propio reporte → se excluye.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: La clasificación MUST incluir `strategy` y `similar_incident_ids` (máx. 3) en triaje y registro (`triage_strategy` en el registro).
- **FR-002**: Antes de clasificar, el agente MUST consultar el historial (abiertos y resueltos, límite 3, similitud ≥ 0.45, excluyendo el propio reporte).
- **FR-003**: Un historial vacío o con error MUST NOT abortar la clasificación.
- **FR-004**: Ante falta de credenciales, error, tiempo agotado o salida fuera del vocabulario válido, el sistema MUST responder con el motor de reglas y `strategy="heuristic_fallback"`.
- **FR-005**: Las entradas vacías MUST rechazarse antes de consultar el historial, el modelo o el almacenamiento.
- **FR-006**: REST, CLI y MCP MUST exponer los mismos campos con el mismo caso de uso.
- **FR-007**: Los contratos previos MUST mantenerse compatibles (cambios solo aditivos).

### Non-Functional Requirements

- **RNF-001 Disponibilidad**: el triaje responde aunque el proveedor de IA no esté disponible.
- **RNF-002 Latencia acotada**: tiempo máximo por invocación al modelo (10 s) y un único reintento.
- **RNF-003 Pruebas offline**: toda la suite corre sin red, sin Docker y sin credenciales reales.
- **RNF-004 Pureza del núcleo**: el dominio y la aplicación no importan librerías de IA ni de agentes (Ruff).

### Key Entities

- **Resultado de triaje**: clasificación + estrategia usada + incidentes de referencia.
- **Incidente de referencia**: incidente histórico parecido (identificador, componente, estado, similitud).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Los 5 escenarios pasan como pruebas automatizadas offline.
- **SC-002**: Las pruebas previas (Semanas 1–3) pasan sin modificaciones.
- **SC-003**: `uv run ruff check src/` termina en `All checks passed!`.

## Assumptions

- El agente solo se activa si existe `GEMINI_API_KEY`; la búsqueda en el historial solo está disponible con PostgreSQL + pgvector (con SQLite el agente clasifica sin referencias).
- La detección de duplicados del Hito 003 / Semana 3 no cambia; usa la clave de correlación producida por el clasificador activo.
