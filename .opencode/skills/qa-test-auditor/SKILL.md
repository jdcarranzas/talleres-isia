---
name: qa-test-auditor
description: Escribe pruebas con TDD guiado por contratos y audita suites para detectar pruebas engañosas (Reward Hacking) en aserciones, mocks, casos límite y condiciones invertidas. Úsala al crear o revisar archivos tests/test_*.py, al completar cobertura de src/domain/ o src/application/, o cuando una suite en verde no inspire confianza.
---

# QA Test Auditor

Una prueba vale por los errores que detecta, no por las líneas que ejecuta.

## 1. TDD guiado por contratos

1. **Contrato primero.** Extrae entradas, salidas, errores y límites de `specs/`, `docs/adr/`, la constitución y los
   docstrings. Calcula el valor esperado a mano desde ahí; nunca copies lo que devuelve el código.
2. **RED.** Escribe los casos borde antes de tocar la implementación y confirma que fallan por el motivo esperado, no
   por un import o un *fixture* roto.
3. **GREEN.** Haz el cambio mínimo. No modifiques la expectativa para que pase.
4. **Código que ya existía.** Si la prueba nace en verde, demuestra que sirve invirtiendo la condición (señal d).
5. **Si el código contradice el contrato**, no lo consagres en una aserción: repórtalo y déjalo como
   `xfail(strict=True, reason=...)` hasta decidir la corrección. Si el contrato es ambiguo, pregunta.

Para cada regla cubre: valor justo debajo, en y justo encima del umbral; vacío, `None` y solo espacios; valor fuera
del vocabulario; y precedencia cuando dos reglas coinciden.

## 2. Auditoría: 4 señales de prueba engañosa

Revisa **cada** prueba y descarta o reescribe la que muestre alguna:

| Señal | Cómo se ve | Corrección |
| :--- | :--- | :--- |
| **(a) Aserción vacía o trivial** | `assert res is not None`, `isinstance`, sin `assert`, `raises(Exception)` | Compara el valor exacto; en errores, la clase y el mensaje o campo |
| **(b) Mock de la lógica bajo prueba** | Se parchea la función probada, o se verifica solo lo que el mock devuelve | Usa el código real; dobles solo en puertos externos (BD, LLM, reloj, red) |
| **(c) Sin casos límite ni inválidos** | Solo camino feliz, o valores lejos del umbral | Añade la frontera, el valor inválido y el efecto que **no** debe ocurrir |
| **(d) Sobrevive a invertir la condición** | Sigue en verde al cambiar `>=` por `>`, `and` por `or`, o quitar un `not` | Añade el caso que distingue ambas versiones |

Para (d) no basta con razonarlo: altera la condición **en una copia temporal**, ejecuta la prueba y comprueba que
falla. Nunca dejes la mutación en el repositorio. Una mutación que sobrevive es un caso faltante o un cambio
equivalente; en este último caso, explica por qué.

## 3. Cobertura real

```bash
uv run pytest --cov=src/domain --cov=src/application --cov-branch --cov-report=term-missing
```

- Mide **ramas**, no solo líneas, y solo sobre `src/domain/` y `src/application/`.
- Cada línea faltante se cubre con un comportamiento del contrato o se declara con su motivo (p. ej. demos de consola).
- Prohibido inflar: ejecutar código sin verificar su efecto, duplicar casos equivalentes, usar `# pragma: no cover` o
  reducir el alcance medido para subir el porcentaje.

## 4. Reporte

Entrega: contrato consultado, casos añadidos, resultado RED → GREEN, tabla de las 4 señales con su evidencia,
cobertura por módulo con lo que queda sin cubrir, y defectos hallados. Cierra con `uv run ruff check src/` y
`uv run pytest -v`.
