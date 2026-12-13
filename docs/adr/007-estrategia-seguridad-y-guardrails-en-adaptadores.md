# ADR-007: Seguridad y guardrails deterministas en los adaptadores, con el dominio puro

- **Estado**: Aceptado
- **Fecha**: 2026-12-13
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: *(Ninguno; complementa ADR-003 y ADR-005)*

---

## 1. Contexto y Problema

IncidentOps recibe texto escrito por terceros y lo entrega a modelos de lenguaje que deciden severidad, equipo y duplicados. El mismo texto queda guardado y vuelve más tarde como contexto recuperado (RAG) o como respuesta a otro agente por MCP. Quien redacta un reporte puede incluir una directiva que degrade una fuga de datos a `P3`, en el reporte mismo o en un incidente histórico que envenena los triajes futuros. Las fronteras HTTP y MCP amplían esa superficie si aceptan a cualquier llamador, entradas sin límite o devuelven detalles internos en los errores.

La decisión es **en qué capa vive la defensa y de qué tipo es**. Es costosa de revertir porque fija qué componentes ven el contenido no confiable, qué puede bloquear una decisión del modelo y si aparece una dependencia externa en el camino crítico del triaje. Restricciones vigentes:

- El dominio es puro y determinista (ADR-003): no conoce prompts, modelos ni protocolos.
- El triaje nunca falla por causa de un proveedor externo (ADR-005).
- Las pruebas corren sin red, y un control de seguridad debe poder probarse igual.
- Un control que bloquea reportes legítimos también es un fallo: oculta incidentes reales.

---

## 2. Opciones Consideradas

1. **Opción A — Guardrails deterministas en los adaptadores**: los adaptadores secundarios sanean y delimitan el contenido externo antes del prompt y validan la decisión del modelo después. Los adaptadores primarios aplican autenticación, límites de entrada, errores genéricos y mínimo privilegio.
   - *Ventajas*: Cada control está en la frontera donde entra el dato. Sin latencia, costo ni dependencias nuevas. Resultado reproducible y comprobable sin red. El dominio no cambia.
   - *Desventajas*: La detección por patrones no cubre paráfrasis, otros idiomas ni ofuscaciones nuevas. Cada agente nuevo debe adoptar los guardrails explícitamente. Los patrones requieren mantenimiento.

2. **Opción B — Modelo o proxy guardia externo (p. ej. Llama Guard)**: un servicio intermedio clasifica cada entrada y salida antes de que llegue al agente.
   - *Ventajas*: Generaliza mejor ante paráfrasis e idiomas. Una política central cubre a todos los agentes sin tocar cada adaptador.
   - *Desventajas*: Añade una llamada a un modelo por triaje, con su latencia, costo y un modo de fallo nuevo: si cae, hay que elegir entre bloquear el triaje o quedar sin protección. Es probabilístico y también puede ser engañado. Está entrenado para contenido dañino general, no para invariantes propios como "una fuga entre organizaciones siempre es `P0`". Exige alojar otro modelo o enviar los reportes a otro tercero.

3. **Opción C — Validación de prompts dentro del dominio**: el motor de reglas detecta directivas y corrige las decisiones.
   - *Ventajas*: Un único punto que protege a cualquier clasificador, también a los futuros. Cercano a las reglas de severidad que se quieren preservar.
   - *Desventajas*: El dominio pasa a conocer conceptos de una tecnología concreta (prompts, etiquetas, inyección) y cambia al ritmo de los ataques, no del negocio. Rompe ADR-003. Además llega tarde: no puede sanear lo que el adaptador ya envió al modelo.

---

## 3. Decisión Arquitectónica

Se elige la **Opción A**. Es la única que respeta a la vez la pureza del dominio, la garantía de que el triaje no depende de otro servicio y las pruebas sin red. La B suma un punto de fallo externo a cambio de cobertura que no incluye nuestros invariantes; la C resuelve el problema en la capa equivocada.

La defensa tiene tres niveles, y ninguno se considera suficiente por sí solo:

- **Antes del modelo**: todo contenido externo, incluido el recuperado del propio historial, se sanea y se entrega delimitado como dato no confiable.
- **Después del modelo**: un piso de seguridad determinista compara la decisión con las señales del reporte. Solo puede elevar la protección, nunca reducirla. Las reglas de negocio se consultan al dominio, no se duplican.
- **En la frontera de entrada**: autenticación, límites y errores sin detalle interno en HTTP; modo solo lectura y etiquetado de contenido no confiable en MCP.

```mermaid
flowchart LR
    EXT(["Contenido externo no confiable"])
    subgraph IN["Adaptadores primarios"]
        HTTP["REST · autenticación, límites, errores genéricos"]
        MCP["MCP · solo lectura, etiquetado"]
    end
    APP["Aplicación · puertos"]
    DOM["Dominio puro · sin prompts ni guardrails"]
    subgraph OUT["Adaptadores secundarios"]
        AG["Agentes LangGraph"]
        GR["Guardrails deterministas"]
        RAG[("Historial semántico")]
    end
    LLM(["Proveedor LLM"])

    EXT --> HTTP & MCP --> APP --> DOM
    AG -. implementa puertos .-> APP
    AG --> GR --> DOM
    RAG -- también no confiable --> GR
    AG --> LLM
```

---

## 4. Consecuencias y Trade-offs

- **Positivas**:
  - El dominio queda intacto y su pureza sigue verificada por el linter.
  - Cada control se prueba sin red con un modelo simulado que ya obedece al atacante, así que la garantía no depende de que el proveedor resista.
  - Sin latencia, costo ni infraestructura adicionales en el triaje.
  - Los mismos guardrails sirven a todos los agentes y cada intervención queda en la traza.

- **Negativas / Trade-offs**:
  - Una paráfrasis nueva puede evadir la detección. En ese caso solo quedan la delimitación, las instrucciones al modelo y el piso para fugas evidentes.
  - El piso protege dos invariantes críticos, no cualquier degradación: un `P1` manipulado a `P3` puede pasar.
  - Ante una directiva detectada se prefiere sobreestimar. Un reporte legítimo que contenga una frase parecida a una orden puede terminar con mayor severidad.
  - Los patrones son deuda de mantenimiento y deben crecer con los casos adversariales que los evadan.
  - La autenticación por clave compartida no identifica usuarios ni permite roles. Necesitarlos exige un ADR nuevo.
