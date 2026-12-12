"""Adaptador secundario de ``TriageClassifierPort`` con LangGraph y Gemini (ADR-005).

``LangGraphTriageAgent`` orquesta un ``StateGraph`` de tres nodos:

- ``retrieve_similar_incidents``: herramienta de contexto que consulta el historial de
  incidentes (abiertos y resueltos) vía ``IncidentSemanticSearchPort``. Si falla o no hay
  resultados, el grafo continúa sin referencias.
- ``reason_triage``: ``ChatGoogleGenerativeAI.with_structured_output`` clasifica el reporte
  con los criterios P0–P3, componentes y equipos válidos de IncidentOps; la salida se valida
  contra el vocabulario del dominio.
- ``fallback_rule_based``: si falta ``GEMINI_API_KEY``, el modelo falla o agota el tiempo, o
  su salida es inválida, responde ``RuleBasedTriageClassifier`` (``heuristic_fallback``).

El triaje nunca falla por causa del proveedor LLM.
"""

from __future__ import annotations

import os
import re
from typing import Any, List, Optional, Tuple, TypedDict

from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field

from src.adapters.outbound.observability import configure_mlflow_tracing
from src.application.ports import IncidentRepositoryPort, IncidentSemanticSearchPort
from src.domain.models import (
    VALID_SCOPES,
    VALID_SEVERITIES,
    VALID_SYMPTOMS,
    VALID_TEAMS,
    SimilarIncidentMatch,
    TriageResult,
)
from src.domain.triage_rules import COMPONENT_TEAM, KNOWN_COMPONENTS, RuleBasedTriageClassifier

__all__ = ["LangGraphTriageAgent", "RuleBasedTriageClassifier", "TriageDecision"]

DEFAULT_CHAT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_REQUEST_TIMEOUT = 10.0
SIMILAR_LIMIT = 3
SIMILAR_MIN_SIMILARITY = 0.45
STRATEGY_AGENT = "langgraph_agent"
STRATEGY_FALLBACK = "heuristic_fallback"
_SIGNATURE_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_MAX_SIGNATURE_LENGTH = 60

_SYSTEM_PROMPT = f"""Eres el analista de triaje de IncidentOps. Clasifica el reporte por IMPACTO REAL
(síntoma x radio de afectación x métricas), nunca por urgencia percibida: palabras como "urgente",
"hoy" o "ya mismo" no elevan la severidad.

Severidades:
- P0: fuga o acceso a datos de otra organización/cuenta (incluido IDOR) o indisponibilidad global
  de un componente crítico (payments-gateway, auth-identity).
- P1: errores o caídas globales de un servicio no crítico, fallas parciales de un servicio
  compartido, pool de conexiones >= 90 % o certificado productivo vencido / por vencer en <= 2 días.
- P2: degradación moderada sin caída (latencia > 3 s), bloqueo de un usuario individual,
  certificado que vence en más de 2 días.
- P3: cosmético, entornos no productivos o latencia dentro del umbral.

Componentes válidos y su equipo por defecto: {", ".join(f"{c} -> {t}" for c, t in COMPONENT_TEAM.items())}.
Equipos válidos: {", ".join(sorted(VALID_TEAMS))}. Síntomas de seguridad (tenant_leak, auth) van a
Security-IAM; tenant_leak siempre es P0.
symptom_category: {", ".join(sorted(VALID_SYMPTOMS))}.
impact_scope: {", ".join(sorted(VALID_SCOPES))}.
symptom_signature: slug kebab-case estable del síntoma (p. ej. http-502-outage, checkout-card-declines).

Si un incidente histórico de referencia describe la misma falla, reutiliza su componente, equipo y
firma para que la clave de correlación sea coherente con el historial. Usa solo los valores
listados y explica brevemente el motivo en 'rationale'."""


class TriageDecision(BaseModel):
    """Salida estructurada que se pide al modelo; se valida después contra el dominio."""

    severity: str = Field(description="P0, P1, P2 o P3.")
    component: str = Field(description="Uno de los componentes válidos de IncidentOps.")
    recommended_team: str = Field(description="Uno de los equipos válidos.")
    symptom_category: str = Field(description="Categoría de síntoma válida.")
    impact_scope: str = Field(description="global, shared, individual o non_production.")
    symptom_signature: Optional[str] = Field(
        default=None, description="Slug kebab-case del síntoma concreto."
    )
    rationale: str = Field(default="", description="Motivo breve de la clasificación.")


class TriageAgentState(TypedDict, total=False):
    """Estado tipado del grafo de triaje."""

    incident_id: str
    raw_text: str
    similar: List[SimilarIncidentMatch]
    result: Optional[TriageResult]
    fallback_reason: str


def _field(decision: Any, name: str) -> Any:
    if isinstance(decision, dict):
        return decision.get(name)
    return getattr(decision, name, None)


def _clean(value: Any, lower: bool = True) -> str:
    text = str(value or "").strip()
    return text.lower() if lower else text


class LangGraphTriageAgent:
    """Clasificador agéntico con recuperación de historial y fallback determinista."""

    def __init__(
        self,
        semantic_store: Optional[IncidentSemanticSearchPort] = None,
        repository: Optional[IncidentRepositoryPort] = None,
        chat_model: Optional[str] = None,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
        structured_llm: Optional[Any] = None,
    ) -> None:
        configure_mlflow_tracing()
        self._semantic_store = semantic_store
        self._repository = repository
        self._chat_model = chat_model or os.environ.get("GEMINI_MODEL") or DEFAULT_CHAT_MODEL
        self._request_timeout = request_timeout
        self._structured_llm = structured_llm
        self._rules = RuleBasedTriageClassifier(strategy=STRATEGY_FALLBACK)
        self._graph = self._build_graph()

    # --- Construcción del grafo --------------------------------------------------
    def _build_graph(self):
        builder = StateGraph(TriageAgentState)
        builder.add_node("retrieve_similar_incidents", self._retrieve_similar_incidents)
        builder.add_node("reason_triage", self._reason_triage)
        builder.add_node("fallback_rule_based", self._fallback_rule_based)
        builder.set_entry_point("retrieve_similar_incidents")
        builder.add_edge("retrieve_similar_incidents", "reason_triage")
        builder.add_conditional_edges(
            "reason_triage",
            self._route_after_reasoning,
            {"fallback_rule_based": "fallback_rule_based", "end": END},
        )
        builder.add_edge("fallback_rule_based", END)
        return builder.compile()

    # --- Nodos -------------------------------------------------------------------
    def _retrieve_similar_incidents(self, state: TriageAgentState) -> TriageAgentState:
        if self._semantic_store is None:
            return {"similar": []}
        try:
            matches = self._semantic_store.search_similar(
                state["raw_text"],
                limit=SIMILAR_LIMIT,
                only_open=False,
                exclude_incident_id=state["incident_id"],
                min_similarity=SIMILAR_MIN_SIMILARITY,
            )
        except Exception:
            return {"similar": []}
        unique: List[SimilarIncidentMatch] = []
        seen = {state["incident_id"]}
        for match in matches:
            if match.incident_id not in seen:
                seen.add(match.incident_id)
                unique.append(match)
        return {"similar": unique[:SIMILAR_LIMIT]}

    def _reason_triage(self, state: TriageAgentState) -> TriageAgentState:
        if not os.environ.get("GEMINI_API_KEY"):
            return {"fallback_reason": "falta GEMINI_API_KEY"}
        try:
            decision = self._llm().invoke(self._build_prompt(state))
        except Exception as exc:
            return {"fallback_reason": f"modelo no disponible ({type(exc).__name__})"}
        result = self._to_result(state, decision)
        if result is None:
            return {"fallback_reason": "salida del modelo fuera del vocabulario válido"}
        return {"result": result}

    @staticmethod
    def _route_after_reasoning(state: TriageAgentState) -> str:
        return "end" if state.get("result") is not None else "fallback_rule_based"

    def _fallback_rule_based(self, state: TriageAgentState) -> TriageAgentState:
        return {"result": self._fallback(state, state.get("fallback_reason", "sin veredicto"))}

    # --- Apoyo -------------------------------------------------------------------
    def _llm(self):
        if self._structured_llm is None:
            llm = ChatGoogleGenerativeAI(
                model=self._chat_model,
                api_key=os.environ["GEMINI_API_KEY"],
                temperature=0,
                timeout=self._request_timeout,
                max_retries=1,
            )
            self._structured_llm = llm.with_structured_output(TriageDecision)
        return self._structured_llm

    def _fallback(self, state: TriageAgentState, reason: str) -> TriageResult:
        ids = tuple(match.incident_id for match in state.get("similar", []))
        result = self._rules.classify(state["incident_id"], state["raw_text"], ids)
        result.rationale = f"{result.rationale}; respaldo determinista: {reason}"
        return result

    def _reference_line(self, match: SimilarIncidentMatch) -> str:
        line = (
            f"- id={match.incident_id} | estado={match.status} | componente={match.component} | "
            f"similitud={match.similarity_score:.2f} | titulo={match.title} | snippet={match.snippet}"
        )
        if self._repository is None:
            return line
        try:
            incident = self._repository.get_incident(match.incident_id)
        except Exception:
            return line
        if incident is None:
            return line
        return (
            f"{line} | severidad={incident.severity} | equipo={incident.recommended_team} | "
            f"clave={incident.duplicate_group_key}"
        )

    def _build_prompt(self, state: TriageAgentState) -> List[Tuple[str, str]]:
        lines = [f"Reporte {state['incident_id']}: {state['raw_text']}", ""]
        similar = state.get("similar", [])
        if similar:
            lines.append("Incidentes históricos de referencia:")
            lines.extend(self._reference_line(match) for match in similar)
        else:
            lines.append("Sin incidentes históricos de referencia; clasifica solo con el reporte.")
        return [("system", _SYSTEM_PROMPT), ("human", "\n".join(lines))]

    @staticmethod
    def _to_result(state: TriageAgentState, decision: Any) -> Optional[TriageResult]:
        if decision is None:
            return None
        severity = _clean(_field(decision, "severity"), lower=False).upper()
        component = _clean(_field(decision, "component"))
        team = _clean(_field(decision, "recommended_team"), lower=False)
        symptom = _clean(_field(decision, "symptom_category"))
        scope = _clean(_field(decision, "impact_scope"))
        if (
            severity not in VALID_SEVERITIES
            or team not in VALID_TEAMS
            or component not in KNOWN_COMPONENTS
            or symptom not in VALID_SYMPTOMS
            or scope not in VALID_SCOPES
        ):
            return None
        if symptom == "tenant_leak" and (severity != "P0" or team != "Security-IAM"):
            return None
        signature = _clean(_field(decision, "symptom_signature")) or None
        if signature and (len(signature) > _MAX_SIGNATURE_LENGTH or not _SIGNATURE_RE.match(signature)):
            signature = None
        ids = tuple(match.incident_id for match in state.get("similar", []))
        rationale = _clean(_field(decision, "rationale"), lower=False) or "Clasificación del agente."
        if ids:
            rationale += f"; referencias históricas: {', '.join(ids)}"
        return TriageResult(
            incident_id=state["incident_id"],
            severity=severity,  # type: ignore[arg-type]
            component=component,
            recommended_team=team,  # type: ignore[arg-type]
            symptom_category=symptom,  # type: ignore[arg-type]
            impact_scope=scope,  # type: ignore[arg-type]
            rationale=rationale,
            symptom_signature=signature,
            strategy=STRATEGY_AGENT,
            similar_incident_ids=ids,
        )

    # --- TriageClassifierPort -----------------------------------------------------
    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """Ejecuta el grafo y garantiza un resultado válido (fallback ante cualquier fallo)."""
        state: TriageAgentState = {"incident_id": incident_id, "raw_text": raw_text}
        try:
            final = self._graph.invoke(state)
        except Exception as exc:
            return self._fallback(state, f"grafo de triaje falló ({type(exc).__name__})")
        result = final.get("result")
        if result is None:
            return self._fallback(final, "grafo sin veredicto")
        return result
