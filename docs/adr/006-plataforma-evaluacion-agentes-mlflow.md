# ADR-006: Plataforma de evaluación de agentes con MLflow 3 autohospedado y aislada del núcleo de negocio

- **Estado**: Aceptado
- **Fecha**: 2026-12-06
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: *(Ninguno; complementa ADR-003, ADR-004 y ADR-005)*

---

## 1. Contexto y Problema

Desde el Hito 005 IncidentOps clasifica y detecta duplicados con agentes LangGraph sobre Gemini, conservando el motor de reglas como *baseline* y respaldo (ADR-005). Las pruebas de aceptación usan dobles de prueba y validan **contratos**, no la calidad de las decisiones del modelo: hoy nadie puede afirmar con datos si el agente supera al motor determinista, en qué casos retrocede, si degrada en silencio al respaldo heurístico o si sus justificaciones están fundamentadas en el reporte. El Hito 006 exige medirlo de forma sistemática y repetible.

La decisión es estructural y costosa de revertir porque fija **qué plataforma registra corridas, métricas y veredictos de jueces LLM**, qué nuevo contenedor entra en la topología de `docker-compose.yml` y qué librería de evaluación pasa a ser dependencia del proyecto. Restricciones vigentes:

- **Aislamiento hexagonal** (ADR-003): ni el dominio ni la aplicación ni los adaptadores primarios pueden conocer librerías de evaluación; Ruff (`TID251`) debe seguir garantizándolo.
- **Coherencia con el runtime local** (ADR-004): la evaluación debe levantarse con Docker Compose junto a los servicios existentes, en la máquina del desarrollador.
- **Integridad de datos**: evaluar exige sembrar y reiniciar un corpus histórico con embeddings; eso **nunca** puede ocurrir sobre la base operativa `db`.
- **Sin costo de licencia ni cuentas externas**: la plataforma debe ser de código abierto con licencia permisiva y funcionar sin registro en un SaaS.
- **Proveedor LLM actual**: el juez debe poder usar Gemini, el mismo proveedor ya aprobado en ADR-005.

---

## 2. Opciones Consideradas

1. **Opción A — MLflow 3 autohospedado (`ghcr.io/mlflow/mlflow:v3.18.0`)**: un único contenedor liviano con *backend store* SQLite sobre un volumen, activado solo bajo el perfil `eval` de Compose junto a una base dedicada `db-eval` (PostgreSQL + pgvector).
   - *Ventajas*: Licencia Apache 2.0, sin cuenta ni costo. Un solo contenedor y bajo consumo de memoria. SDK unificado de GenAI: `mlflow.genai.evaluate()` para corridas comparables, decorador `@scorer` para métricas deterministas y `make_judge` para jueces LLM con proveedores intercambiables por URI, incluido `gemini:/<modelo>`. Las corridas nombradas dentro de un experimento hacen trivial comparar *baseline* y agente. Ya está fijado en `pyproject.toml`, así que no hace falta una dependencia nueva.
   - *Desventajas*: El paquete `mlflow` es pesado y arrastra muchas dependencias transitivas. Su API de GenAI evoluciona rápido entre versiones menores, por lo que imagen y SDK deben mantenerse alineados. Con SQLite el servidor no admite concurrencia de escritura alta, aunque eso basta para uso local. Su UI de trazas es menos especializada que la de herramientas nativas de LLM.

2. **Opción B — LangSmith junto a `openevals` / `agentevals`**: el estándar nativo del ecosistema LangChain/LangGraph.
   - *Ventajas*: Integración de primera clase con LangGraph: trazas por nodo sin instrumentación adicional, *datasets* y comparaciones de experimentos muy maduros, y evaluadores predefinidos para trayectorias de agentes.
   - *Desventajas*: El plan gratuito solo existe en la nube y exige cuenta y envío de los reportes de incidentes a un tercero. El autohospedaje está restringido al plan Enterprise de pago y se despliega sobre Kubernetes. Incumple las restricciones de costo, de cuentas externas y de coherencia con Docker Compose.

3. **Opción C — Arize Phoenix autohospedado**: un contenedor liviano basado en OpenTelemetry.
   - *Ventajas*: Un solo contenedor, trazas estándar OpenTelemetry/OpenInference independientes del proveedor y una buena UI de inspección de trazas y de *datasets*.
   - *Desventajas*: Se distribuye bajo **Elastic License 2.0**, que no es una licencia OSI y restringe ofrecerlo como servicio gestionado. El ecosistema Python está dividido en varios paquetes (`arize-phoenix`, `arize-phoenix-evals`, `arize-phoenix-otel`, instrumentadores), lo que aumenta la superficie de dependencias que hay que versionar juntas. Su orientación es la observabilidad de trazas más que el registro comparativo de corridas.

4. **Opción D — Langfuse autohospedado**: núcleo de código abierto bajo licencia MIT.
   - *Ventajas*: Licencia permisiva, UI muy completa para trazas, *prompts*, *datasets* y puntuaciones, con soporte de LLM-as-a-Judge y buena integración con LangChain.
   - *Desventajas*: La topología autohospedada v3 despliega entre 6 y 7 contenedores (web, *worker*, PostgreSQL, ClickHouse, Redis y almacenamiento S3 compatible como MinIO). El consumo de RAM es alto para un portátil de desarrollo y multiplica la topología de dos servicios de ADR-004. La operación (migraciones, *buckets*, colas) es desproporcionada para un hito de evaluación local.

---

## 3. Decisión Arquitectónica

Se elige la **Opción A: MLflow 3 autohospedado**. Es la única opción que cumple a la vez las cuatro restricciones: licencia permisiva sin cuenta externa, un único contenedor coherente con Docker Compose, un SDK que integra en un solo modelo métricas deterministas y jueces LLM sobre Gemini, y ninguna dependencia nueva que instalar. LangSmith queda descartado por costo y nube obligatoria; Phoenix, por su licencia no OSI y su ecosistema fragmentado; Langfuse, por una topología de 6–7 contenedores desproporcionada para desarrollo local.

La decisión fija además tres fronteras estructurales:

- **Código de evaluación fuera del núcleo**: toda la suite (datasets, *scorers*, jueces, *runners* y siembra) reside en `evals/`, que consume `src/` como cliente externo y nunca a la inversa. `mlflow` queda prohibido por Ruff en el dominio, la aplicación y los adaptadores primarios.
- **Infraestructura de evaluación bajo demanda**: `mlflow` y `db-eval` existen solo en el perfil `eval` de Compose. `docker compose up` sigue levantando únicamente `api` y `db`.
- **Datos operativos intocables**: la siembra y el reinicio del corpus histórico ocurren solo en `db-eval`, con una guarda que rechaza cualquier destino que coincida con la base operativa.

```mermaid
flowchart LR
    subgraph Core["src/ (Arquitectura Hexagonal · sin mlflow, TID251)"]
        direction TB
        INB["adapters/inbound · REST, CLI, MCP"]
        APP["application · IncidentService + puertos"]
        DOM["domain · RuleBasedTriageClassifier, modelos"]
        OUT["adapters/outbound · LangGraph agents, pgvector, repos"]
        INB --> APP --> DOM
        OUT -. implementa puertos .-> APP
    end

    subgraph Evals["evals/ (fuera del núcleo de negocio)"]
        DS["datasets golden"]
        SC["scorers @scorer + make_judge"]
        RUN["runners mlflow.genai.evaluate"]
        SEED["siembra aislada del corpus"]
    end

    subgraph Default["Compose · perfil por defecto"]
        API["api"]
        DB[("db · PostgreSQL operativo")]
    end

    subgraph EvalProfile["Compose · profiles: [eval]"]
        DBE[("db-eval · PostgreSQL + pgvector")]
        MLF["mlflow v3.18.0 · SQLite en volumen"]
    end

    GEM(["Gemini · gemini:/ juez y agente"])

    API --> INB
    OUT --> DB
    RUN -- consume como cliente --> DOM
    RUN -- consume como cliente --> OUT
    SEED --> DBE
    RUN -- corridas y métricas --> MLF
    SC -- juez LLM --> GEM
    OUT -. en evaluación apunta a .-> DBE
```

---

## 4. Consecuencias y Trade-offs

- **Positivas**:
  - La calidad de los agentes se vuelve medible y comparable: cada cambio de modelo, *prompt* o umbral se contrasta contra el *baseline* determinista en corridas nombradas y persistentes.
  - El núcleo hexagonal permanece intacto y verificable por Ruff. La evaluación puede evolucionar o sustituirse sin tocar `src/`.
  - La topología por defecto (ADR-004) no crece: la infraestructura de evaluación se levanta solo bajo demanda y no compromete la base operativa.
  - Sin costo de licencia ni dependencia de un SaaS. Los reportes de incidentes solo salen hacia el proveedor LLM ya aprobado.
  - El juez se parametriza por modelo, así que se puede cambiar de juez sin cambiar código.

- **Negativas / Trade-offs**:
  - `mlflow` es una dependencia pesada del entorno de desarrollo, y la imagen del servidor y el SDK cliente deben actualizarse juntos ante cambios de la API GenAI.
  - Los jueces LLM no son deterministas y tienen costo y cuota. Por eso sus veredictos requieren auditoría periódica contra el juicio humano, y la suite automatizada solo verifica su construcción, nunca su respuesta.
  - Un juez del mismo proveedor que el agente evaluado puede compartir sesgos. Se mitiga combinando siempre métricas deterministas sobre contratos estructurados con el juez.
  - El *backend* SQLite de MLflow no está pensado para equipos concurrentes ni para CI compartido. Llevarlo a un servidor compartido requeriría un ADR nuevo (por ejemplo, PostgreSQL como *backend store* y almacenamiento de artefactos dedicado).
  - Hay más superficie operativa que mantener: un volumen de corridas, una segunda base PostgreSQL y una guarda de seguridad sobre `EVAL_DATABASE_URL`.
