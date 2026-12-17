# IncidentOps (talleres-isia)

@AGENTS.md

## Reglas adicionales para Claude Code

- `AGENTS.md` (importado arriba) es el manual operativo y manda en todo lo del dominio: capas hexagonales, ADRs, skills y
  comandos. Este archivo solo agrega lo necesario para adoptar el estándar de proyectos (`../CLAUDE.md` →
  `ci-standard/STANDARD.md`).
- **Perfil: service.** El repo adopta `ci-standard@v1` con el workflow `python.yml`.
- Las historias de `docs/historias/` son trabajo de plataforma y calidad: **no pasan por Spec Kit**. Una historia = una rama
  `io-NN-<tema>` = un PR. Si una historia cambia una decisión registrada, se emite un ADR nuevo (no se reescriben los aceptados).
- **Ningún job de CI llama a Gemini ni a otro LLM.** Las evals con juez quedan como ejecución manual.
- Comportamiento de la aplicación: **no cambia** salvo que la historia lo pida (`/ready`, contrato OpenAPI). Los 317 tests
  existentes siguen en verde en cada PR.
- README público en inglés; specs, ADRs, historias y bitácoras en español.
- Definición de terminado: `just check` en verde en local y CI en verde con `ci-standard@v1`; el PR dice qué cambió, qué no
  cambió y cómo se validó.
