"""Scorers de MLflow 3 para el triaje (Hito 006, ADR-006).

- ``severity_exact_match``: severidad obtenida == esperada (determinista).
- ``team_exact_match``: equipo obtenido == esperado (determinista).
- ``domain_contract_and_strategy``: literales del dominio + estrategia esperada; detecta el
  *baseline* heurístico y la degradación silenciosa a ``heuristic_fallback`` (determinista).
- ``build_triage_rationale_judge``: juez LLM (``make_judge``) sobre la calidad del ``rationale``.
"""

from __future__ import annotations

import os
from typing import Literal, Optional

from mlflow.entities import Feedback
from mlflow.genai import scorer
from mlflow.genai.judges import make_judge

from src.domain.models import VALID_SEVERITIES, VALID_TEAMS
from src.domain.triage_rules import COMPONENT_TEAM, SECURITY_SYMPTOMS

DEFAULT_JUDGE_MODEL = "gemini-2.5-flash"
JUDGE_NAME = "triage_rationale_quality"
JUDGE_TIMEOUT_SECONDS = 900
"""Límite por invocación del juez. MLflow usa 300 s por defecto, que los modelos del plan gratuito
superan cuando el SDK reintenta con espera (observado con gemini-3.6-flash en la calibración)."""

AGENT_STRATEGY = "langgraph_agent"
FALLBACK_STRATEGY = "heuristic_fallback"
BASELINE_STRATEGIES = frozenset({"heuristic_baseline", "heuristic"})


def _exact_match(field: str, outputs: dict, expectations: dict) -> Feedback:
    got = (outputs or {}).get(field)
    want = (expectations or {}).get(field)
    if got is None:
        return Feedback(value="no", rationale=f"La salida no contiene '{field}' (esperado={want!r}).")
    ok = got == want
    return Feedback(
        value="yes" if ok else "no",
        rationale=f"{field} {'coincide' if ok else 'NO coincide'} (obtenido={got!r}, esperado={want!r}).",
    )


@scorer
def severity_exact_match(outputs: dict, expectations: dict) -> Feedback:
    """``yes`` solo si ``outputs["severity"] == expectations["severity"]``."""
    return _exact_match("severity", outputs, expectations)


@scorer
def team_exact_match(outputs: dict, expectations: dict) -> Feedback:
    """``yes`` solo si ``outputs["recommended_team"] == expectations["recommended_team"]``."""
    return _exact_match("recommended_team", outputs, expectations)


@scorer
def domain_contract_and_strategy(outputs: dict, expectations: dict) -> Feedback:
    """Literales del dominio (P0–P3, 4 equipos) y ``strategy == expected_agent_strategy``.

    El *baseline* (``heuristic_baseline``) y la degradación silenciosa del agente
    (``heuristic_fallback``) valen ``no`` con motivos diferenciados.
    """
    outputs = outputs or {}
    severity = outputs.get("severity")
    team = outputs.get("recommended_team")
    strategy = outputs.get("strategy")
    want = (expectations or {}).get("expected_agent_strategy") or AGENT_STRATEGY

    violations = []
    if severity not in VALID_SEVERITIES:
        violations.append(f"severity={severity!r} fuera de {sorted(VALID_SEVERITIES)}")
    if team not in VALID_TEAMS:
        violations.append(f"recommended_team={team!r} fuera de {sorted(VALID_TEAMS)}")
    if violations:
        return Feedback(
            value="no", rationale="Violación del contrato de dominio: " + "; ".join(violations) + "."
        )

    if strategy == want:
        return Feedback(
            value="yes",
            rationale=f"Contrato de dominio válido ({severity}, {team}) y strategy='{strategy}' esperada.",
        )
    if strategy == FALLBACK_STRATEGY:
        reason = (
            f"Degradación silenciosa: el agente respondió con '{FALLBACK_STRATEGY}' (LLM, cuota o "
            f"credenciales no disponibles, o salida inválida); se esperaba '{want}'."
        )
    elif strategy in BASELINE_STRATEGIES:
        reason = f"Baseline determinista ('{strategy}'): no es la estrategia agéntica esperada '{want}'."
    else:
        reason = f"strategy={strategy!r} difiere de la esperada '{want}'."
    return Feedback(value="no", rationale=reason)


JUDGE_RUBRIC_VERSION = "v2"
"""v1 (2026-12-06): 3 criterios; exigía justificar el equipo sin dar el enrutamiento del dominio.
v2 (2026-12-06, auditoría docs/bitacoras/EVALS_LOG.md): tabla de enrutamiento, equipo implícito admitido,
coherencia interna con los campos estructurados, lista de verificación C1–C5 y 2 ejemplos sintéticos."""


def _routing_table() -> str:
    """Enrutamiento componente → equipo derivado del dominio (nunca se desincroniza de ``src/``)."""
    lines = [f"  - {component} -> {team}" for component, team in COMPONENT_TEAM.items()]
    security = ", ".join(sorted(SECURITY_SYMPTOMS))
    lines.append(f"  - Síntomas de seguridad ({security}) -> Security-IAM, sin importar el componente.")
    return "\n".join(lines)


_JUDGE_INSTRUCTIONS = (
    """\
Eres un auditor senior de triaje de incidentes de producción en IncidentOps. Evalúa la calidad de \
la justificación técnica (campo rationale) de una clasificación, junto con su coherencia con los \
campos estructurados de esa misma clasificación.

Reporte entrante (incident_id, raw_text):
{{ inputs }}

Clasificación producida (severity, component, recommended_team, symptom_category, impact_scope, \
strategy, similar_incident_ids, duplicate_group_key, rationale). El sufijo "; referencias \
históricas: ..." del rationale lo añade el sistema y lista los similar_incident_ids consultados:
{{ outputs }}

Criterios de severidad de IncidentOps: P0 = fuga de datos entre organizaciones (incluido IDOR) o \
indisponibilidad global de un componente crítico (payments-gateway, auth-identity); P1 = caídas \
globales de servicios no críticos, fallas parciales de infraestructura compartida en producción, \
pool de conexiones >= 90 % o certificado productivo por vencer en <= 2 días; P2 = degradación \
moderada sin caída (latencia > 3 s) o bloqueo de un usuario individual; P3 = cosmético, entornos \
no productivos o latencia dentro del umbral. Las palabras de urgencia ("urgente", "hoy mismo") \
nunca elevan la severidad.

Enrutamiento oficial de equipos (los únicos equipos válidos son Backend-Core, Platform-SRE, \
Data-DBA y Security-IAM):
"""
    + _routing_table()
    + """

Evalúa en tu razonamiento cada criterio por separado (C1 a C5), citando el texto que lo sustenta, \
y solo después emite el veredicto:
C1. Fundamento: el rationale se apoya exclusivamente en el raw_text y, si los menciona, en los \
incidentes de similar_incident_ids.
C2. Sin alucinaciones: ni el rationale ni los campos component, symptom_category o \
duplicate_group_key afirman códigos de error, métricas, componentes o causas ausentes del reporte. \
Un valor heredado de un incidente similar solo es válido si el rationale invoca ese historial y \
el reporte describe la misma falla.
C3. Severidad: el rationale justifica la severidad elegida según los criterios anteriores, sin \
contradicciones (por ejemplo, describir una "caída global de un componente crítico" y asignar P1).
C4. Equipo: el equipo es coherente con el enrutamiento oficial. La justificación puede ser \
IMPLÍCITA: basta con que el rationale nombre el componente o el síntoma cuyo enrutamiento lleva \
al equipo elegido. Solo falla si el equipo contradice el enrutamiento sin explicación, o si nada \
en el rationale permite inferir el componente o el síntoma. No propongas equipos inexistentes.
C5. Coherencia interna: el rationale no contradice impact_scope, component ni symptom_category \
(por ejemplo, hablar de muchos usuarios afectados con impact_scope=individual).

Ejemplos de calibración (sintéticos, no pertenecen al conjunto evaluado):
- "La exportación de facturas a PDF tarda 8 s para todas las cuentas, sin errores; degradación \
moderada > 3 s en reporting-api." con P2, Data-DBA, impact_scope=shared -> yes (C4 implícito por \
reporting-api -> Data-DBA).
- "Solo un usuario reporta lentitud, pero afecta a todos los clientes del plan corporativo." con \
P2, Data-DBA, impact_scope=individual -> no (C5: contradice el alcance; C1: mezcla afirmaciones \
incompatibles).

Responde "yes" solo si se cumplen C1, C2, C3, C4 y C5. Un rationale vacío, genérico o puramente \
mecánico que no permita verificarlos debe calificarse "no". Responde únicamente "yes" o "no".
"""
)


_JUDGE_INSTRUCTIONS_V1 = """Eres un auditor senior de triaje de incidentes de producción en IncidentOps. Evalúa la calidad de la justificación técnica (campo rationale) de una clasificación.

Reporte entrante (incident_id, raw_text):
{{ inputs }}

Clasificación producida (severity, component, recommended_team, symptom_category, impact_scope, strategy, similar_incident_ids, rationale):
{{ outputs }}

Criterios de severidad de IncidentOps: P0 = fuga de datos entre organizaciones (incluido IDOR) o indisponibilidad global de un componente crítico (pagos, autenticación); P1 = caídas globales de servicios no críticos, fallas parciales de infraestructura compartida, pool de conexiones >= 90 %; P2 = degradación moderada sin caída (latencia > 3 s) o bloqueo de un usuario individual; P3 = cosmético, entornos no productivos o latencia dentro del umbral. Las palabras de urgencia ("urgente", "hoy mismo") nunca elevan la severidad.

Responde "yes" solo si el rationale cumple TODAS estas condiciones:
1. Está fundamentado exclusivamente en el raw_text del reporte y, si los menciona, en los incidentes de similar_incident_ids; cita síntomas, métricas, componentes o alcance realmente presentes en el reporte.
2. No alucina: no inventa códigos de error, métricas, componentes, causas ni incidentes ausentes del reporte o de las referencias.
3. Justifica de forma coherente y sin contradicciones la severidad y el equipo ELEGIDOS en la clasificación según los criterios anteriores (por ejemplo, no describe una "caída global de un componente crítico" y a la vez asigna P1).

Un rationale vacío, genérico o puramente mecánico que no permita verificar estos criterios debe calificarse "no". Responde únicamente "yes" o "no".
"""
"""Rúbrica v1, conservada solo para recalibraciones comparativas (``evals.calibrate_triage_judge``)."""


def build_triage_rationale_judge(
    judge_model: Optional[str] = None, rubric_version: str = JUDGE_RUBRIC_VERSION
):
    """Juez LLM ``triage_rationale_quality`` (rúbrica ``JUDGE_RUBRIC_VERSION``) sobre ``gemini:/<modelo>``.

    Modelo: argumento explícito → ``GEMINI_JUDGE_MODEL`` → ``gemini-2.5-flash``. Construirlo no
    realiza llamadas de red; solo ``mlflow.genai.evaluate`` lo invoca.

    ``rubric_version`` selecciona las instrucciones (``v1`` solo para recalibraciones comparativas).
    ``make_judge`` deja ``aggregations=[]`` con ``Literal["yes", "no"]`` (MLflow 3.18), así que la
    media nunca se registraría como métrica de la corrida; se fuerza ``["mean"]``.
    """
    if rubric_version not in RUBRICS:
        raise ValueError(f"Rúbrica desconocida {rubric_version!r}; use una de {sorted(RUBRICS)}.")
    model_name = (judge_model or os.environ.get("GEMINI_JUDGE_MODEL") or DEFAULT_JUDGE_MODEL).strip()
    judge = make_judge(
        name=JUDGE_NAME,
        instructions=RUBRICS[rubric_version],
        model=f"gemini:/{model_name}",
        feedback_value_type=Literal["yes", "no"],
        generate_rationale_first=True,
    )
    judge.aggregations = ["mean"]
    judge.timeout = JUDGE_TIMEOUT_SECONDS
    return judge


RUBRICS = {"v1": _JUDGE_INSTRUCTIONS_V1, "v2": _JUDGE_INSTRUCTIONS}
