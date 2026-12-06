"""Scorers de MLflow 3 para la detección de duplicados abiertos.

- ``duplicate_decision_exact``: decisión y conjunto ``duplicate_of`` exactos (determinista).
- ``short_circuit_strategy``: la ruta del grafo coincide con la esperada (determinista, sin trazas).
- ``build_dedup_rationale_judge``: juez LLM (``make_judge``) sobre la fundamentación del ``rationale``.
"""

from __future__ import annotations

import os
from typing import Literal, Optional

from mlflow.entities import Feedback
from mlflow.genai import scorer
from mlflow.genai.judges import make_judge

DEFAULT_JUDGE_MODEL = "gemini-2.5-flash"
JUDGE_TIMEOUT_SECONDS = 900
"""Límite por invocación del juez (MLflow usa 300 s por defecto; ver ``triage_scorers``)."""

AGENT_STRATEGY = "langgraph_semantic_agent"
SHORT_CIRCUIT_STRATEGY = "semantic_short_circuit"
FALLBACK_STRATEGY = "heuristic_fallback"

STRATEGY_ALIASES = {"langgraph_semantic": AGENT_STRATEGY}
"""``LangGraphDuplicateDetector`` emite ``strategy="langgraph_semantic"`` cuando el LLM verifica
candidatos; el golden dataset lo etiqueta como ``langgraph_semantic_agent``. Se normaliza aquí
para no modificar ``src/``."""


def normalize_strategy(strategy: Optional[str]) -> str:
    value = (strategy or "").strip()
    return STRATEGY_ALIASES.get(value, value)


@scorer
def duplicate_decision_exact(outputs: dict, expectations: dict) -> Feedback:
    """``yes`` solo si coinciden ``is_duplicate`` y el conjunto exacto de ``duplicate_of``."""
    got_flag = bool(outputs.get("is_duplicate"))
    want_flag = bool(expectations.get("is_duplicate"))
    got_ids = set(outputs.get("duplicate_of") or [])
    want_ids = set(expectations.get("duplicate_of") or [])

    flag_ok = got_flag == want_flag
    ids_ok = got_ids == want_ids
    parts = [
        f"is_duplicate {'coincide' if flag_ok else 'NO coincide'} "
        f"(obtenido={got_flag}, esperado={want_flag})",
        f"duplicate_of {'coincide' if ids_ok else 'NO coincide'} "
        f"(obtenido={sorted(got_ids)}, esperado={sorted(want_ids)})",
    ]
    if not ids_ok:
        missing, extra = sorted(want_ids - got_ids), sorted(got_ids - want_ids)
        if missing:
            parts.append(f"faltan={missing}")
        if extra:
            parts.append(f"sobran={extra}")
    return Feedback(value="yes" if flag_ok and ids_ok else "no", rationale="; ".join(parts) + ".")


@scorer
def short_circuit_strategy(outputs: dict, expectations: dict) -> Feedback:
    """Valida ``outputs["strategy"]`` frente a ``expected_agent_strategy`` (sin trazas).

    ``heuristic_fallback`` siempre es ``no``. Si se espera ``semantic_short_circuit`` se exige
    exactamente esa ruta; en cualquier otro caso se exige ``langgraph_semantic_agent``.
    """
    raw_strategy = outputs.get("strategy")
    got = normalize_strategy(raw_strategy)
    expected_label = expectations.get("expected_agent_strategy")
    want = SHORT_CIRCUIT_STRATEGY if expected_label == SHORT_CIRCUIT_STRATEGY else AGENT_STRATEGY

    if got == FALLBACK_STRATEGY:
        return Feedback(
            value="no",
            rationale=(
                f"El detector degradó a '{FALLBACK_STRATEGY}' (store, LLM o credenciales no "
                f"disponibles); se esperaba '{want}'."
            ),
        )
    ok = got == want
    shown = f"'{raw_strategy}'" + (f" (≡ '{got}')" if got != raw_strategy else "")
    return Feedback(
        value="yes" if ok else "no",
        rationale=f"strategy={shown} {'coincide con' if ok else 'difiere de'} la esperada '{want}'.",
    )


_JUDGE_INSTRUCTIONS = """\
Eres un auditor de incidentes de producción. Evalúa si la justificación de un detector de \
incidentes duplicados está bien fundamentada.

Reporte entrante (incident_id, title, raw_text, duplicate_group_key):
{{ inputs }}

Salida del detector (is_duplicate, duplicate_of, strategy, rationale, candidate_ids):
{{ outputs }}

Verdad de referencia (is_duplicate, duplicate_of, expected_agent_strategy, notes):
{{ expectations }}

Responde "yes" solo si se cumplen TODAS estas condiciones sobre el campo rationale de la salida:
1. Es coherente con la decisión tomada: si is_duplicate es true justifica por qué los IDs de \
duplicate_of describen la misma falla o causa raíz; si es false explica por qué no hay duplicado.
2. Cita síntomas reales presentes en el raw_text del reporte entrante (códigos de error, \
componentes, métricas) y no inventa causas, componentes ni datos ausentes en el reporte.
3. Distingue correctamente un falso positivo (mismo dominio o vocabulario, pero síntoma o causa \
raíz distintos) de un duplicado real, de forma consistente con la verdad de referencia y sus notes.

Una justificación genérica, vacía, puramente mecánica (por ejemplo, solo "comparten la clave") que \
no permita verificar el criterio 3, o que contradiga la verdad de referencia, debe calificarse "no".
Responde únicamente "yes" o "no".
"""


def build_dedup_rationale_judge(judge_model: Optional[str] = None):
    """Juez LLM ``dedup_rationale_groundedness`` (Gemini, por defecto ``gemini-2.5-flash``)."""
    model_name = (judge_model or os.environ.get("GEMINI_JUDGE_MODEL") or DEFAULT_JUDGE_MODEL).strip()
    judge = make_judge(
        name="dedup_rationale_groundedness",
        instructions=_JUDGE_INSTRUCTIONS,
        model=f"gemini:/{model_name}",
        feedback_value_type=Literal["yes", "no"],
        generate_rationale_first=True,
    )
    # make_judge deja aggregations=[] con Literal["yes", "no"] (MLflow 3.18): sin esto la media
    # del juez nunca se registra como métrica de la corrida.
    judge.aggregations = ["mean"]
    judge.timeout = JUDGE_TIMEOUT_SECONDS
    return judge
