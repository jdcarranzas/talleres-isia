# ADR-008: Liveness y readiness en endpoints separados

- **Estado**: Aceptado
- **Fecha**: 2026-12-17
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: `ADR-004` (parcialmente: el chequeo de salud con consulta real pasa de `GET /health` a `GET /ready`)

---

## 1. Contexto y Problema

Desde ADR-004, `GET /health` consulta la base y responde `503` si no hay conexión. Un solo endpoint contesta así dos preguntas distintas: si el proceso está vivo y si puede atender tráfico. Un orquestador actúa diferente ante cada una: reinicia lo que no está vivo y deja de enviar tráfico a lo que no está listo. Con el contrato actual, una caída de la base haría reiniciar APIs sanas, lo que no arregla la base y borra el estado en memoria.

El perfil `service` del estándar exige `/health` y `/ready`. La decisión es costosa de revertir porque los healthchecks y los monitores externos dependen de ese contrato.

---

## 2. Opciones Consideradas

1. **Opción A — `/health` como liveness puro y `/ready` con la consulta a la base**:
   - *Ventajas*: Cada endpoint responde una pregunta y sigue la convención de los orquestadores. Una caída de la base no provoca reinicios.
   - *Desventajas*: Cambia un contrato publicado: quien vigile la base con `/health` debe pasar a `/ready`.

2. **Opción B — Conservar `/health` y agregar `/ready` con la misma consulta**:
   - *Ventajas*: Ningún consumidor cambia.
   - *Desventajas*: Dos endpoints equivalentes y ninguno de liveness; el problema de los reinicios queda igual.

---

## 3. Decisión Arquitectónica

Se elige la **Opción A**:

| Endpoint | Pregunta | Respuesta |
|---|---|---|
| `GET /health` | ¿El proceso responde? | `200 {"status": "ok"}`, sin tocar la base |
| `GET /ready` | ¿Puede atender tráfico? | `200 {"status": "ok", "database": "connected"}` o `503 {"status": "error", "database": "unavailable"}` |

Ambos son públicos, como lo era `/health` en ADR-007. La imagen usa `/health` en su `HEALTHCHECK`. `docker-compose.yml` usa `/ready`, para que `api` se siga declarando sana solo si la base responde (spec 004). El comando `health` de la CLI y la herramienta `check_health` de MCP no cambian: siguen consultando la base.

---

## 4. Consecuencias y Trade-offs

- **Positivas**: Los reinicios dependen solo del proceso; el tráfico depende de la base. Es el mismo caso de uso (`IncidentService.check_health`), así que dominio y aplicación no cambian.
- **Negativas / Trade-offs**: Los consumidores de `/health` que esperaban el campo `database` o el `503` deben migrar. El nombre `health` significa cosas distintas en HTTP (liveness) y en CLI y MCP (base de datos).
