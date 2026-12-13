# Roadmap de Producto y Operaciones — IncidentOps

| Hito | Nombre | Resultado de negocio esperado |
| :--- | :--- | :--- |
| **H001** | Triaje multi-interfaz | Clasificar y enrutar reportes de forma determinista, sin guardarlos, para consumo inmediato desde la web y la terminal. |
| **H002** | Resumen de incidentes activos | Consultar desde la web y la terminal cuántos incidentes siguen activos, cuántos incumplieron su SLA y filtrar por componente. |
| **H003** | Ciclo de vida, duplicados y SLA | Registrar los incidentes entrantes de forma persistente, avisar si ya existe otro equivalente abierto y auditar su SLA en cualquier instante. |
| **H004** | Persistencia relacional dedicada y runtime en contenedores | Ejecutar el servicio de forma reproducible en contenedores con una base de datos relacional dedicada y un chequeo real de conectividad. |
| **H005** | Triaje agéntico con respaldo determinista | Clasificar severidad, componente, equipo y clave de correlación con un agente inteligente que se apoya en incidentes históricos similares, conservando el motor de reglas como respaldo automático en REST, CLI y MCP. |
| **H006** | Evaluación Sistemática de Agentes (Graders & Evals) | Disponer de una suite reproducible que compare cuantitativamente los clasificadores deterministas heredados frente a los agentes LangGraph en métricas exactas y calidad de justificación (LLM-as-a-Judge), sobre una plataforma de evaluación autohospedada en contenedores. |
| **H007** | Endurecimiento de Seguridad en Adaptadores y Quality Gates | Impedir que un reporte o un incidente histórico manipulado degrade, desvíe u oculte un incidente crítico (V1 triaje y V2 duplicados), que un cliente MCP actúe con más privilegio del debido (V3) o que la API y su contenedor queden expuestos (V4), con la defensa en los adaptadores, el dominio intacto y compuertas de calidad y seguridad en cada cambio. |

> El *cómo* (contratos, librerías, rutas) se decide en cada especificación, plan o ADR; este roadmap solo fija el *hacia dónde*.
