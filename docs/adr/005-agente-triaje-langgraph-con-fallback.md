# ADR-005: Triaje agéntico con LangGraph y Gemini detrás de `TriageClassifierPort` con fallback determinista

- **Estado**: Aceptado
- **Fecha**: 2026-11-29
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: `ADR-003` y `docs/constitution.md` (parcialmente: la restricción de "motor de triaje exclusivamente determinista por reglas en el dominio"; el motor de reglas pasa a ser *baseline* y mecanismo de fallback detrás de un puerto)

---

## 1. Contexto y Problema

Desde el Hito 001 la clasificación de severidad, componente, equipo y clave de correlación (`duplicate_group_key`) la decide `classify_incident_report` en `src/domain/triage_rules.py` mediante expresiones regulares sobre el texto normalizado. El enfoque es determinista y auditable, pero es **puramente léxico** y falla en tres casos observados:

- **Reportes parafraseados** (p. ej. INC-3102 en clase): el mismo síntoma descrito sin las palabras clave esperadas cae en `unclassified` o en un síntoma genérico, rompiendo la correlación con incidentes equivalentes.
- **Falsos positivos por palabras aisladas**: términos como "hoy" coinciden con patrones de urgencia o de alcance sin aportar impacto real, y el texto circundante no se interpreta.
- **Falsos negativos de seguridad**: un IDOR (acceso a recursos de otra organización cambiando un identificador) no contiene los literales de `tenant_leak`, así que puede quedar por debajo de P0 y lejos de `Security-IAM`.

Un clasificador basado en LLM con recuperación de incidentes históricos similares mejora la comprensión semántica, pero introduce no determinismo, latencia, costo, cuota y dependencia de red y credenciales. IncidentOps debe seguir triando **sin conexión, sin cuota o sin `GEMINI_API_KEY`**, y las pruebas deben correr offline.

La decisión es estructural y costosa de revertir: define dónde vive la lógica de clasificación, qué capa conoce los SDKs de LLM y orquestación, y cómo se garantiza la disponibilidad. Restricciones vigentes: Arquitectura Hexagonal (ADR-003), dominio solo con stdlib verificado por Ruff (`TID251`), paridad REST ↔ CLI ↔ MCP y un `IncidentSemanticSearchPort` ya existente para búsqueda por similitud. La recuperación usa **solo el historial de incidentes**, sin playbooks ni runbooks externos.

---

## 2. Opciones Consideradas

1. **Opción A — Reemplazar `triage_rules.py` dentro de `src/domain/` invocando Gemini directamente desde el dominio**:
   - *Ventajas*: Un único punto de clasificación sin indirección nueva; menos módulos; el cambio parece local a un archivo.
   - *Desventajas*: Acopla el núcleo a `langchain-google-genai`, red y credenciales, violando ADR-003 y las reglas `TID251` del dominio; el dominio deja de ser determinista y probable sin infraestructura; sin un respaldo estructural, una caída del proveedor o la falta de cuota deja sin triaje a REST, CLI y MCP a la vez; la búsqueda de similares obligaría al dominio a conocer el almacén vectorial.

2. **Opción B — Introducir `TriageClassifierPort` en la capa de aplicación, conservar `RuleBasedTriageClassifier` en el dominio como fallback e implementar `LangGraphTriageAgent` como adaptador secundario que reutiliza `IncidentSemanticSearchPort`**:
   - *Ventajas*: El dominio sigue puro y determinista; `IncidentService` depende solo del puerto, así que REST, CLI y MCP heredan el nuevo comportamiento sin cambios de lógica; el agente (`StateGraph` con un nodo de recuperación de incidentes similares y otro de clasificación con `ChatGoogleGenerativeAI`) queda confinado a `src/adapters/outbound/`; el fallback al motor de reglas ante error, tiempo agotado o ausencia de credenciales es una propiedad del adaptador y no de cada canal; las pruebas sustituyen LLM y búsqueda semántica por dobles de prueba.
   - *Desventajas*: Un puerto, un adaptador y un contrato de resultado más (`strategy`, `similar_incident_ids`) que mantener; dos motores cuyas salidas deben validarse contra el mismo vocabulario del dominio; el resultado del agente ya no es reproducible bit a bit.

3. **Opción C — Mantener solo reglas deterministas y ampliar diccionarios y sinónimos en `triage_rules.py`**:
   - *Ventajas*: Cero dependencias nuevas, latencia y costo nulos, determinismo total.
   - *Desventajas*: No resuelve la paráfrasis de forma general: cada caso nuevo exige otra expresión regular, aumentando falsos positivos y el costo de mantenimiento; no aprovecha el historial de incidentes ya indexado; no cumple el objetivo del Hito 005.

---

## 3. Decisión Arquitectónica

Se elige la **Opción B**. Es la única que incorpora comprensión semántica sin romper ADR-003: la clasificación pasa a ser un **puerto** cuya implementación por defecto es el motor de reglas del dominio y cuya implementación agéntica vive en un adaptador secundario. El adaptador **siempre** puede delegar en `RuleBasedTriageClassifier`, de modo que la disponibilidad del triaje no depende del proveedor LLM, y la salida del agente se valida contra las severidades, componentes y equipos definidos en el dominio antes de aceptarse. Cada resultado declara la estrategia usada y los incidentes históricos consultados, para que REST, CLI y MCP los expongan de forma uniforme.

ADR-003 se conserva en lo esencial (dirección de dependencias y pureza del dominio); solo se reemplaza su premisa de que el triaje es exclusivamente determinista y se decide únicamente en el dominio.

```mermaid
flowchart LR
    subgraph Inbound["src/adapters/inbound (primarios)"]
        REST["API REST · FastAPI"]
        CLI["CLI · Typer"]
        MCP["Servidor MCP · stdio"]
    end
    subgraph App["src/application"]
        SVC["IncidentService"]
        TPORT["TriageClassifierPort"]
        SPORT["IncidentSemanticSearchPort"]
    end
    subgraph Domain["src/domain (núcleo puro, solo stdlib)"]
        RULES["RuleBasedTriageClassifier · classify_incident_report"]
        MODELS["models (vocabulario de severidad, componente, equipo)"]
    end
    subgraph Outbound["src/adapters/outbound (secundarios)"]
        AGENT["LangGraphTriageAgent · StateGraph + ChatGoogleGenerativeAI"]
        VEC["Búsqueda semántica (pgvector / doble de prueba)"]
    end
    REST --> SVC
    CLI --> SVC
    MCP --> SVC
    SVC --> TPORT
    SVC --> MODELS
    RULES -. implementa .-> TPORT
    AGENT -. implementa .-> TPORT
    AGENT -- "fallback" --> RULES
    AGENT --> SPORT
    VEC -. implementa .-> SPORT
    RULES --> MODELS
```

---

## 4. Consecuencias y Trade-offs

- **Positivas**: Mejor clasificación de reportes parafraseados y de síntomas de seguridad sin literales; dominio intacto, puro y verificable por Ruff; disponibilidad garantizada por el fallback determinista (sin red, sin cuota o sin credenciales el servicio sigue respondiendo); paridad REST ↔ CLI ↔ MCP por estructura, ya que todos consumen el mismo caso de uso; trazabilidad mediante `strategy` y `similar_incident_ids`; el proveedor LLM o el orquestador se pueden sustituir implementando el mismo puerto.
- **Negativas / Trade-offs**: Resultados no deterministas cuando responde el agente, por lo que la aceptación BDD debe usar dobles de prueba y validar contratos, no textos del modelo; latencia y costo por invocación, acotados con tiempo máximo; nuevas dependencias de infraestructura (`langgraph`, `langchain-google-genai`) y gestión de secretos; riesgo de deriva entre las salidas del agente y el vocabulario del dominio, mitigado validando contra el dominio y degradando al motor de reglas; mayor superficie de prueba (rutas de éxito, error, tiempo agotado y ausencia de credenciales).
