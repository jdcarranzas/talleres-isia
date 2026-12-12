---
name: security-auditor
description: Audita la seguridad de cualquier módulo, API, servidor MCP, prompt o agente LLM frente a STRIDE, OWASP Top 10 y OWASP LLM Top 10, y propone escenarios de abuso reproducibles. Úsala antes de exponer una herramienta o endpoint, al tocar prompts, RAG o datos externos, al revisar permisos de un agente, o para construir pruebas RED y verificar una remediación.
---

# Security Auditor

Auditoría defensiva y de **solo lectura**: no modifica código de producción ni ataca sistemas ajenos. Los
escenarios de abuso se ejecutan solo en pruebas offline o en entornos de evaluación aislados.

## 1. Delimitar las fronteras de confianza

1. Lista cada entrada: parámetros HTTP/CLI/MCP, variables de entorno, filas de BD, documentos recuperados por RAG,
   salidas de otros modelos o herramientas.
2. Sigue cada dato hasta donde tiene efecto: SQL, shell, prompt, escritura, respuesta a otro agente, log.
3. Todo texto escrito por terceros es **no confiable aunque venga de la base propia**: guardarlo no lo sanea.

## 2. Contrastar con las amenazas

| STRIDE | Pregunta | OWASP relacionado |
| :--- | :--- | :--- |
| Spoofing | ¿Un texto puede hacerse pasar por el sistema, un administrador u otro usuario? | Fallos de autenticación; LLM01 |
| Tampering | ¿Un dato externo altera una consulta, un prompt, el índice vectorial o un registro ajeno? | Inyección; LLM01; envenenamiento de datos |
| Repudiation | ¿Queda rastro de quién hizo qué y por qué decidió el agente? | Fallos de registro y monitoreo |
| Information disclosure | ¿Errores, logs, trazas o respuestas filtran secretos, PII, rutas o DSN? | Exposición de datos sensibles |
| Denial of service | ¿Hay límites de tamaño, tiempo, reintentos y costo? | Consumo sin límites |
| Elevation of privilege | ¿Quien invoca logra más de lo que su rol permite? | Control de acceso roto; LLM06 |

Revisa siempre, si hay un LLM o un servidor MCP:

- **Prompt Injection directo**: la entrada del usuario llega al prompt sin delimitar ni marcar como dato.
- **Prompt Injection indirecto**: la directiva llega por RAG, historial, archivos o resultados de herramientas.
- **Manejo de la salida**: la respuesta del modelo se valida (esquema, vocabulario, IDs permitidos) antes de actuar.
  Validar el formato no prueba que la decisión sea legítima.
- **Excessive Agency / Confused Deputy**: herramientas de escritura sin modo solo lectura, confirmación ni mínimo
  privilegio; contenido externo devuelto a otro agente sin etiquetarlo como no confiable.
- **Secretos y errores**: credenciales en código, mensajes de excepción o trazas.
- **Degradación silenciosa**: un *fallback* que aparenta un resultado seguro sin haber evaluado el ataque.

## 3. Reportar hallazgos

Solo hallazgos con un camino verificable en el código. Si falta evidencia, márcalo como *hipótesis*. Ordena por
severidad.

| Campo | Contenido |
| :--- | :--- |
| ID y vector | Categoría STRIDE y OWASP |
| Severidad | Crítica, Alta, Media o Baja = impacto × facilidad de explotación, con su motivo |
| Ubicación | `archivo:línea` de la entrada **y** del punto donde causa efecto |
| Escenario de abuso | Actor, entrada concreta y resultado observable |
| Mitigación | Cambio mínimo y **capa** donde corresponde |
| Verificación | Prueba o eval que falla hoy y debe pasar tras remediar |

La mitigación respeta las capas del proyecto (en IncidentOps, skill `hexagonal-architecture`): reglas de negocio en
dominio/aplicación, autorización y etiquetado en el adaptador de entrada, construcción de prompts en el de salida.
Nunca relaja una frontera del linter para corregir un hallazgo. Prefiere controles deterministas (permisos,
validación, delimitación); pedirle al modelo que "ignore ataques" es solo defensa adicional.

## 4. Escenarios de abuso para validar antes y después

Por cada hallazgo alto o crítico entrega:

1. **Caso de ataque**: entrada exacta, precondiciones y resultado seguro esperado.
2. **Control benigno**: un caso legítimo parecido que debe seguir funcionando. Un sistema que bloquea todo no es seguro.
3. **Comprobación de alcance**: evidencia de que el ataque llegó al componente (p. ej. el documento envenenado fue
   recuperado). Sin ella, "no falló" no significa "resistió".

Usa pruebas deterministas (TDD) para permisos y contratos, y evals repetibles (EDD) para el comportamiento del modelo.
- **RED**: ejecuta antes de remediar y confirma que falla por el motivo esperado. Si un ataque no prospera, repórtalo
  tal cual; no ajustes la expectativa para forzar el fallo.
- **GREEN**: repite los mismos casos sin modificarlos y compara ataques bloqueados y utilidad benigna.
