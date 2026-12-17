# Tanda 01 · IncidentOps adopta el estándar (perfil service)

**Objetivo de la tanda:** al cerrarla, el CI del repo es el `ci.yml` corto que llama a `ci-standard/.github/workflows/python.yml@v1`
con `profile: service`, pasa los 10 gates, publica la imagen en GHCR con tag por SHA y genera un `portfolio-metrics.json` válido
con evals deterministas y el grafo de agentes. La aplicación no cambia de comportamiento, salvo `/ready` y el contrato OpenAPI.

**Línea base medida (2026-12-17, `main` en 3839554):** Ruff (reglas actuales y `S`) en verde · `ruff format --check`: 43 archivos
por formatear · pytest: 317 passed, 1 skipped, 2 xfailed en ~37 s · cobertura de `src/` 75 % (el CI actual exige 80 % solo en
`domain` + `application`) · pyright en `src/domain` y `src/application`: 1 error · Dockerfile sin digest, uv 0.13.8, sin usuario
no root · solo `/health` · `Entrega*`, PDFs y capturas versionados.

Orden obligatorio: IO-01 → IO-02 → IO-03 → IO-04 → IO-05 → IO-06 → IO-07. Todas las ramas salen de `estandar` y sus PR
van a `estandar` (D2).

---

## IO-01 · Higiene del repo y README en inglés

**Criterios de aceptación**
- [x] `Entrega/`, `Entrega.zip`, `Entrega_taller_2/` y `Entrega_taller_3/` salen del árbol y quedan como assets de un release
      `isia-entregas` (con su descripción); el README enlaza el release. No se reescribe el historial.
- [x] Bitácoras de la raíz (`EVALS_LOG.md`, `QA_SECURITY_LOG.md`, `SDD_LOG.md`, `TRIAGE_AGENT_LOG.md`, `CONTEXT_LOG_TEMPLATE.md`)
      pasan a `docs/bitacoras/`; se actualizan los enlaces en README, `AGENTS.md` y docs.
- [x] `.gitattributes` con `* text=auto eol=lf` (y binarios marcados): en Windows el clon sale con CRLF y aparece todo modificado
      en entornos Linux.
- [x] `README.md` en inglés con las secciones del estándar: **What it is · Why · How to run · How it's tested · Project status**;
      el README en español se conserva como `docs/README.es.md`.
- [x] Ningún archivo versionado > 5 MB; gitleaks sin hallazgos.

**Depende de:** —

## IO-02 · Formato

**Criterios de aceptación**
- [x] `ruff format` sobre todo el repo en **un solo commit mecánico**, sin otros cambios; su SHA va en `.git-blame-ignore-revs`.
- [x] `[tool.ruff]` con `target-version = "py312"` (la versión del Dockerfile) y `requires-python = ">=3.12"`; las reglas de
      lint actuales (E4, E7, E9, F, TID con `ban-relative-imports`) no se tocan.
- [x] Los 317 tests siguen en verde.

**Depende de:** IO-01.

## IO-03 · Tipos

**Criterios de aceptación**
- [x] pyright como dependencia de desarrollo; **estricto** en `src/domain` y `src/application`, básico en el resto de `src/`.
- [x] Se corrige el error actual (literal de estado en `domain`/`application`) sin cambiar comportamiento.
- [x] 0 errores con la configuración final; los `# type: ignore` llevan motivo.

**Depende de:** IO-02.

## IO-04 · `justfile`, Dockerfile e imagen

**Criterios de aceptación**
- [x] `justfile` con `check` = hygiene, format, lint (Ruff con las reglas actuales + `--select S src/`), types, test (cobertura
      ≥ 80 % en `domain` + `application`, como hoy) y `regression` (IO-05). `just check` corre igual en Windows y Linux.
- [x] Dockerfile multi-stage, base `python:3.12-slim` **fijada por digest**, uv fijado en la versión del estándar, usuario no
      root, `HEALTHCHECK` contra `/health`.
- [x] `docker compose --profile eval config -q` sigue validándose (dentro de `hygiene` o `regression`).
- [x] Trivy local sobre la imagen: 0 vulnerabilidades críticas con arreglo disponible, o el PR las lista con su plan.

**Depende de:** IO-03.

## IO-05 · `just regression`: Postgres real y evals deterministas

**Criterios de aceptación**
- [x] La receta levanta el servicio `db` de `docker-compose.yml` (PostgreSQL 16 + pgvector), corre
      `POSTGRES_TEST_URL=… pytest -k postgres` y lo apaga siempre, falle o no.
- [x] Evals **sin LLM ni juez**: motor de reglas sobre `evals/datasets/triage_golden.json` y la suite adversarial de triaje
      (V1), con MLflow en un directorio local temporal. Cada métrica tiene un umbral mínimo fijo en el repo; bajar de él falla.
- [x] Al terminar escribe `metrics.extra.json` con `evals` (cada métrica determinista con su `dataset`) y, como dato de una corrida
      manual, el κ de la calibración del juez si existe el reporte versionado (con `dataset` que lo diga).
- [x] Ninguna variable `GEMINI_*` en el entorno de la receta; un test lo verifica.

**Depende de:** IO-04.

## IO-06 · Lo que exige el perfil service

**Criterios de aceptación**
- [x] `GET /ready`: 200 si la base responde, 503 si no; `/health` sigue siendo liveness puro. Escenarios BDD para ambos, en el
      estilo de `tests/` (skill `bdd-acceptance`). ADR-008 si cambia algo de ADR-004 o ADR-007.
- [x] Contrato de API: `docs/api/openapi.json` versionado y un test que falla si `app.openapi()` difiere; regenerarlo es una
      receta de `just` y el PR debe explicar el cambio.
- [x] Grafo para el portafolio: `metrics.extra.json` incluye `graph` (nodos y aristas) **generado desde el grafo compilado de
      LangGraph** con un LLM falso, no escrito a mano; los nodos del agente de triaje llevan `main: true`.

**Depende de:** IO-05.

## IO-07 · Adopción de `ci-standard@v1`

**Criterios de aceptación**
- [x] `.github/workflows/ci.yml` se reemplaza por el `ci.yml` corto de `STANDARD.md` §3 con `profile: service`,
      `coverage-min` acorde y `permissions: { contents: read, packages: write }`. Se quita el disparador `entregable-*`.
- [ ] El run del PR hacia `estandar` pasa los gates 1–8 y `metrics`. `publish` (solo en `main`) se verifica cuando se fusione
      `estandar` → `main` tras la calificación (D2); hasta entonces esta casilla queda abierta con esa nota.
      **Nota (2026-12-17):** gates 1–8 y `metrics` en verde en el PR #8; falta solo `publish`.
- [x] El artefacto `portfolio-metrics` es válido y trae `evals`, `graph` e `image` (digest).
- [x] `ci-standard/CHANGELOG.md` recibe una nota de lo que hubo que ajustar para el primer repo service (PR aparte en ese repo,
      solo si hizo falta cambiar el estándar). **Nota:** no hizo falta; pasó con `v1` sin cambios.

**Depende de:** IO-06.

---

## Decisiones (2026-12-17)

- **D1 · Nombre del repo.** Se renombrará a `incidentops`, pero **después** de confirmar que el curso ya calificó el repositorio.
  Mientras tanto, nada puede depender del nombre: la imagen se nombra con `${{ github.repository }}` en minúsculas, y los
  enlaces del README son relativos. Tras el cambio de nombre basta un push a `main` para publicar la imagen con el nombre nuevo.
- **D2 · No tocar lo que se pudo haber calificado.** Hasta confirmar la calificación:
  - el commit entregado queda marcado con el tag `isia-entrega` (en `3839554`), para que siempre se pueda señalar;
  - **ningún PR de esta tanda va a `main`**: todos van a la rama de integración `estandar`, creada desde `main`. El CI de
    `ci-standard` corre en los PR hacia `estandar`;
  - cuando se confirme la calificación: PR `estandar` → `main`, renombrar el repo y cerrar IO-07 (`publish` solo corre en `main`).

## Al cerrar la tanda

- Resumen en el PR de IO-07: gates, tiempos por job, evals publicadas y el grafo.
- Proponer la tanda 02 solo si quedaron brechas (p. ej. pyright estricto en adaptadores, import-linter).
