# Feature Specification: Adaptador primario MCP para agentes

**Feature Branch**: `005-mcp-server`

**Created**: 2026-11-28

**Status**: Draft

**Input**: User description: "Necesitamos que un cliente LLM pueda triar, registrar, resumir y auditar incidentes desde MCP, reutilizando exactamente los mismos casos de uso que la API y la CLI, sin acceso directo a la base de datos ni a librerías de agentes."

## Clarifications

### Session 2026-11-28

- Q: ¿Qué transporte usa el servidor? → A: `stdio`; el canal estándar de salida queda reservado al protocolo JSON-RPC y los diagnósticos van exclusivamente al canal estándar de error.
- Q: ¿Cómo se obtiene la persistencia? → A: Composición única por proceso a partir de `DATABASE_URL`; el adaptador no conoce drivers ni repositorios concretos.
- Q: ¿Se crea un servicio nuevo por herramienta? → A: No; una sola instancia por proceso, para que los incidentes registrados sobrevivan entre invocaciones (incluido el almacenamiento en memoria).
- Q: ¿Qué estado tiene un incidente registrado desde MCP? → A: Siempre `OPEN`; las transiciones de estado quedan fuera de alcance.
- Q: ¿Qué devuelve el chequeo de salud cuando la base no responde? → A: Un resultado normal `{"status": "error", "database": "unavailable"}`, no un error de protocolo, para que el agente pueda razonar sobre el estado.
- Q: ¿Cómo se reportan los errores de negocio? → A: Como error de herramienta con mensaje legible (entrada vacía, fecha inválida, incidente inexistente, referencia anterior a la creación); los fallos de persistencia usan un mensaje genérico sin credenciales y el detalle completo solo va al canal de error.
- Q: ¿Qué ve el agente de cada herramienta? → A: Su descripción es la documentación de la función, por lo que debe ser extensa y estructurada en funcionamiento/efectos, argumentos, salida y errores.
- Q: ¿Se añaden capacidades de negocio nuevas? → A: No; las cinco herramientas reflejan capacidades ya expuestas por REST y CLI, manteniendo paridad de contratos.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Clasificar reportes desde un agente (Priority: P1)

Un agente conversacional recibe el texto de un reporte y necesita la clasificación determinista antes de decidir a quién avisar, sin registrar nada todavía.

**Why this priority**: Es la capacidad de triaje que da valor inmediato y no tiene efectos secundarios.

**Independent Test**: Invocar `triage_incident` con un reporte real devuelve severidad, componente y equipo; el resumen posterior no incluye ese identificador.

**Acceptance Scenarios**:

1. **Given** un reporte de "HTTP 502 Bad Gateway en todas las transacciones de la pasarela de pagos", **When** el agente invoca `triage_incident` con `incident_id=INC-1001`, **Then** recibe un objeto con `incident_id`, `severity`, `component`, `recommended_team`, `symptom_category`, `impact_scope`, `rationale`, `consistency_ratio` y `duplicate_group_key`, y no se crea ningún incidente.
2. **Given** un `incident_id` o un `raw_text` vacío o solo con espacios, **When** el agente invoca `triage_incident`, **Then** recibe un error de herramienta con un mensaje legible que nombra el campo inválido, sin traza de pila.

---

### User Story 2 - Registrar incidentes y detectar duplicados abiertos (Priority: P1)

Operaciones pide al agente que registre el reporte entrante y necesita saber si ya existe otro equivalente abierto.

**Why this priority**: Sin registro persistente no hay ciclo de vida ni auditoría posterior.

**Independent Test**: Registrar dos reportes equivalentes devuelve `is_duplicate=true` en el segundo, dentro del mismo proceso.

**Acceptance Scenarios**:

1. **Given** un proceso recién iniciado sin incidentes, **When** el agente invoca `create_incident` con `title` y `raw_text` válidos y sin `incident_id` ni `created_at`, **Then** recibe `status="OPEN"`, un identificador `INC-<HEX8>`, `created_at` en ISO 8601, la clasificación completa, `is_duplicate=false` y `duplicate_of=[]`.
2. **Given** un incidente equivalente ya abierto con identificador `INC-1001`, **When** el agente registra otro reporte equivalente, **Then** recibe `is_duplicate=true` y `duplicate_of=["INC-1001"]`.
3. **Given** un `created_at` que no cumple ISO 8601 o un `incident_id` enviado vacío, **When** el agente invoca `create_incident`, **Then** recibe un error de herramienta legible y el incidente no se registra.

---

### User Story 3 - Consultar resumen y SLA (Priority: P1)

Operaciones pregunta al agente cómo van los incidentes activos y cuánto SLA lleva consumido uno concreto en un instante de referencia.

**Why this priority**: Es la información con la que se decide escalar.

**Independent Test**: Un P2 registrado el viernes a las 17:00 y auditado el lunes a las 09:00 consume solo 120 minutos hábiles.

**Acceptance Scenarios**:

1. **Given** un incidente P2 registrado el viernes `2026-11-06T17:00:00`, **When** el agente invoca `evaluate_incident_sla` con referencia `2026-11-09T09:00:00`, **Then** recibe `elapsed_minutes=120`, `allowed_minutes=480`, `remaining_minutes=360`, `is_breached=false` y `requires_escalation=false`.
2. **Given** tres incidentes activos de componentes distintos y uno de ellos incumplido, **When** el agente invoca `get_active_incidents_summary` sin filtro, **Then** recibe `total_active=3`, `breached_count=1`, `reference_time` en ISO 8601, `component=null` y un elemento por incidente con `incident_id`, `title`, `component`, `severity`, `status`, `elapsed_minutes`, `is_breached` y `requires_escalation`; **and given** el mismo resumen con `component="payments-gateway"`, **then** solo aparecen los incidentes de ese componente.
3. **Given** un identificador inexistente o una `reference_time` anterior a `created_at` del incidente, **When** el agente invoca `evaluate_incident_sla`, **Then** recibe un error de herramienta legible que distingue "no existe" de "referencia anterior a la creación".

---

### User Story 4 - Verificar disponibilidad desde el agente (Priority: P2)

Plataforma necesita que el agente compruebe la conectividad real con la base antes de pedirle operaciones que persisten.

**Why this priority**: Evita diagnósticos engañosos cuando la base está caída, sin bloquear las herramientas de solo lectura.

**Independent Test**: Con la base disponible devuelve `connected`; con la base inaccesible devuelve `unavailable` sin lanzar error de protocolo.

**Acceptance Scenarios**:

1. **Given** una base disponible, **When** el agente invoca `check_health`, **Then** recibe `{"status": "ok", "database": "connected"}`.
2. **Given** una base inaccesible, **When** el agente invoca `check_health`, **Then** recibe `{"status": "error", "database": "unavailable"}` como resultado normal y el detalle del fallo solo aparece en el canal de error.

---

### User Story 5 - Operar el servidor como comando y descubrir herramientas (Priority: P2)

Soporte arranca el servidor desde la terminal y lo conecta a un cliente MCP, que descubre las herramientas y decide cuándo usarlas a partir de sus descripciones.

**Independent Test**: `uv run incidentops-mcp` arranca con `stdio` y, al cerrar la entrada, termina sin escribir en el canal del protocolo nada que no sea JSON-RPC.

**Acceptance Scenarios**:

1. **Given** el repositorio sincronizado, **When** soporte ejecuta `uv run incidentops-mcp`, **Then** el servidor arranca en `stdio`, atiende el saludo del protocolo y termina limpiamente al cerrarse la entrada.
2. **Given** un cliente MCP conectado, **When** solicita la lista de herramientas, **Then** obtiene exactamente `triage_incident`, `create_incident`, `get_active_incidents_summary`, `evaluate_incident_sla` y `check_health`, cada una con una descripción extensa que detalla funcionamiento y efectos, argumentos, salida y errores.

### Edge Cases

- Diagnóstico escrito en el canal del protocolo (por ejemplo, un saludo de arranque): rompe el cliente; debe ir solo al canal de error.
- Base caída durante `create_incident` o `evaluate_incident_sla`: error de herramienta con mensaje genérico de persistencia, sin cadenas de conexión ni credenciales.
- `reference_time` sin zona horaria: se interpreta en hora de negocio (America/Bogota), igual que en REST y CLI.
- Dos invocaciones consecutivas dentro del mismo proceso: el segundo registro ve el primero como posible duplicado.
- Herramienta inexistente solicitada por el cliente: error de protocolo estándar, sin afectar a las demás.
- Entradas con espacios alrededor: se recortan antes de validar.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: El sistema MUST exponer un adaptador primario MCP sobre `stdio` ejecutable con `uv run incidentops-mcp`.
- **FR-002**: El adaptador MUST delegar toda la lógica en los casos de uso existentes; MUST NOT reimplementar triaje, SLA, duplicados ni acceso a datos.
- **FR-003**: El adaptador MUST obtener la persistencia solo por composición a partir de `DATABASE_URL`, sin importar drivers de base de datos ni almacenes vectoriales.
- **FR-004**: El adaptador MUST NOT depender de librerías de agentes ni de proveedores de modelos.
- **FR-005**: El sistema MUST exponer las herramientas `triage_incident`, `create_incident`, `get_active_incidents_summary`, `evaluate_incident_sla` y `check_health` con las firmas acordadas.
- **FR-006**: `create_incident` MUST persistir el incidente en estado `OPEN` y MUST informar `is_duplicate` y `duplicate_of`.
- **FR-007**: Toda escritura diagnóstica MUST dirigirse al canal estándar de error; el canal estándar de salida MUST contener únicamente el protocolo.
- **FR-008**: Cada herramienta MUST declarar una descripción extensa con funcionamiento y efectos, argumentos (formato y comportamiento de opcionales nulos), estructura de salida y errores posibles.
- **FR-009**: Los errores de validación, de incidente inexistente y de fecha inválida MUST reportarse como error de herramienta legible; los fallos de persistencia MUST usar un mensaje genérico sin credenciales.
- **FR-010**: Las herramientas MUST mantener los mismos contratos observables que REST y CLI (mismos nombres de campo y formatos ISO 8601).
- **FR-011**: El adaptador MUST usar una única instancia del servicio por proceso para preservar el estado entre invocaciones.

### Non-Functional Requirements

- **RNF-001 Pureza del canal**: ningún byte ajeno a JSON-RPC en la salida estándar, verificado por prueba automatizada.
- **RNF-002 Fronteras**: `uv run ruff check src/` debe seguir en `All checks passed!`; el nuevo adaptador respeta las prohibiciones de importación de la capa inbound.
- **RNF-003 Determinismo**: mismos argumentos y mismo reloj inyectado producen las mismas salidas.
- **RNF-004 Simplicidad**: un solo archivo de adaptador, sin duplicar lógica de negocio ni añadir dependencias.
- **RNF-005 Arranque**: `uv run incidentops-mcp` funciona tras `uv sync` sin pasos manuales adicionales.

### Key Entities

- **Herramienta MCP**: nombre, descripción extensa, parámetros con tipo y opcionalidad, y forma del resultado.
- **Resultado de triaje**: severidad, componente, equipo recomendado, categoría de síntoma, alcance, justificación, consistencia y clave de duplicados.
- **Incidente registrado**: identificador, título, componente, severidad, estado, fecha de creación/resolución, equipo y clave de duplicados.
- **Evaluación de SLA**: minutos consumidos, permitidos y restantes, incumplimiento y escalamiento.
- **Resumen de activos**: instante de referencia, filtro de componente, total activo, incumplidos y detalle por incidente.
- **Estado de salud**: estado del servicio y de la conectividad con la base.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Los 12 escenarios de aceptación pasan como pruebas automatizadas sin red, sin Docker y sin dependencia del orden de ejecución.
- **SC-002**: Una prueba dedicada demuestra que la salida estándar del proceso solo contiene mensajes del protocolo y que todo diagnóstico aparece en el canal de error.
- **SC-003**: `uv run ruff check src/` y `uv run pytest -v` terminan en verde.
- **SC-004**: Un cliente MCP descubre las cinco herramientas y puede completar el recorrido triar → registrar → resumir → auditar → comprobar salud en un solo proceso.

## Assumptions

- El cliente MCP se ejecuta en la misma máquina o contenedor y habla `stdio`; no hay autenticación ni transporte HTTP en este hito.
- La base de datos ya está disponible y configurada por `DATABASE_URL`; este hito no cambia el esquema.
- Las transiciones de estado (`IN_PROGRESS`, `ESCALATION_REQUIRED`, `RESOLVED`) siguen fuera de alcance.
- La verbosidad de las descripciones no afecta al rendimiento del protocolo en este volumen.
- El empaquetado del proyecto se habilita con un backend de construcción estándar para publicar el comando `incidentops-mcp`.
