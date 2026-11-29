"""Adaptadores secundarios de detección de duplicados abiertos.

``HeuristicDuplicateDetector`` encapsula la búsqueda determinista por
``duplicate_group_key`` del repositorio. ``LangGraphDuplicateDetector`` añade una capa
semántica: recupera candidatos por similitud coseno con pgvector y deja que un modelo de
Gemini confirme cuáles son duplicados reales (misma falla o causa raíz probable).

El grafo tiene tres nodos (``retrieve_candidates``, ``verify_duplicates`` y
``fallback_heuristic``) y un único enrutador condicional. Cualquier fallo del store
vectorial, del LLM, del tiempo de espera o la ausencia de ``GEMINI_API_KEY`` degrada al
fallback heurístico sin romper el registro del incidente.
"""

from __future__ import annotations

import os
from typing import List, Optional, TypedDict

from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field

from src.application.ports import IncidentRepositoryPort, IncidentSemanticSearchPort
from src.domain.models import DuplicateDetectionResult, SimilarIncidentMatch

DEFAULT_CHAT_MODEL = "gemini-3.5-flash-lite"
CANDIDATE_LIMIT = 5
SEMANTIC_MIN_SIMILARITY = 0.50
DEFAULT_REQUEST_TIMEOUT = 10.0

_SYSTEM_PROMPT = (
    "Eres un analista de incidentes de producción. Recibes un reporte nuevo y una lista "
    "de incidentes abiertos recuperados por similitud semántica. Decide únicamente "
    "cuáles son duplicados reales: describen la misma falla o una causa raíz muy "
    "probablemente idéntica. Rechaza falsos positivos, incluidos incidentes del mismo "
    "componente que tratan un síntoma distinto. Usa solo identificadores presentes en "
    "la lista de candidatos y explica brevemente el motivo en 'rationale'."
)


class _DuplicateVerdict(BaseModel):
    """Veredicto estructurado que devuelve el modelo de lenguaje."""

    duplicate_ids: List[str] = Field(
        default_factory=list,
        description="Identificadores de los candidatos que son duplicados reales.",
    )
    rationale: str = Field(
        default="",
        description="Motivo breve de la decisión (misma falla o causa raíz).",
    )


class DuplicateDetectionState(TypedDict, total=False):
    """Estado tipado del grafo de detección de duplicados."""

    incident_id: str
    title: str
    raw_text: str
    duplicate_group_key: str
    candidates: List[SimilarIncidentMatch]
    retrieval_failed: bool
    result: Optional[DuplicateDetectionResult]


class HeuristicDuplicateDetector:
    """Fallback determinista: duplicados abiertos con la misma ``duplicate_group_key``."""

    def __init__(self, repository: IncidentRepositoryPort) -> None:
        self._repository = repository

    def detect_open_duplicates(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
    ) -> DuplicateDetectionResult:
        """Busca incidentes abiertos que comparten la clave de duplicados del dominio."""
        matches = self._repository.find_open_duplicates(
            duplicate_group_key, exclude_incident_id=incident_id
        )
        ids = [match.incident_id for match in matches]
        if ids:
            rationale = (
                f"{len(ids)} incidente(s) abierto(s) comparten la clave "
                f"'{duplicate_group_key}'."
            )
        else:
            rationale = f"Sin incidentes abiertos con la clave '{duplicate_group_key}'."
        return DuplicateDetectionResult(
            is_duplicate=bool(ids),
            duplicate_of=ids,
            strategy="heuristic",
            rationale=rationale,
            candidate_ids=ids,
        )


class LangGraphDuplicateDetector:
    """Detección semántica con LangGraph y verificación por LLM, con fallback heurístico."""

    def __init__(
        self,
        semantic_store: IncidentSemanticSearchPort,
        repository: IncidentRepositoryPort,
        chat_model: Optional[str] = None,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
    ) -> None:
        self._semantic_store = semantic_store
        self._heuristic = HeuristicDuplicateDetector(repository)
        self._chat_model = chat_model or os.environ.get("GEMINI_MODEL") or DEFAULT_CHAT_MODEL
        self._request_timeout = request_timeout
        self._structured_verifier = None
        self._graph = self._build_graph()

    # --- Construcción del grafo --------------------------------------------------
    def _build_graph(self):
        builder = StateGraph(DuplicateDetectionState)
        builder.add_node("retrieve_candidates", self._retrieve_candidates)
        builder.add_node("verify_duplicates", self._verify_duplicates)
        builder.add_node("fallback_heuristic", self._fallback_heuristic)
        builder.set_entry_point("retrieve_candidates")
        builder.add_conditional_edges(
            "retrieve_candidates",
            self._route_after_retrieval,
            {
                "verify_duplicates": "verify_duplicates",
                "fallback_heuristic": "fallback_heuristic",
                "end": END,
            },
        )
        builder.add_edge("verify_duplicates", END)
        builder.add_edge("fallback_heuristic", END)
        return builder.compile()

    # --- Nodos -------------------------------------------------------------------
    def _retrieve_candidates(self, state: DuplicateDetectionState) -> DuplicateDetectionState:
        query = f"{state['title']}\n{state['raw_text']}"
        try:
            candidates = list(
                self._semantic_store.search_similar(
                    query,
                    limit=CANDIDATE_LIMIT,
                    only_open=True,
                    exclude_incident_id=state["incident_id"],
                    min_similarity=SEMANTIC_MIN_SIMILARITY,
                )
            )
        except Exception:
            return {"retrieval_failed": True, "candidates": []}
        if not candidates:
            return {
                "retrieval_failed": False,
                "candidates": [],
                "result": DuplicateDetectionResult(
                    is_duplicate=False,
                    duplicate_of=[],
                    strategy="semantic_short_circuit",
                    rationale=(
                        "Sin candidatos abiertos con similitud >= "
                        f"{SEMANTIC_MIN_SIMILARITY:.2f}; no se invocó al LLM."
                    ),
                    candidate_ids=[],
                ),
            }
        return {"retrieval_failed": False, "candidates": candidates}

    def _route_after_retrieval(self, state: DuplicateDetectionState) -> str:
        if state.get("retrieval_failed"):
            return "fallback_heuristic"
        if not state.get("candidates"):
            return "end"
        return "verify_duplicates"

    def _verify_duplicates(self, state: DuplicateDetectionState) -> DuplicateDetectionState:
        candidates = state.get("candidates", [])
        if not os.environ.get("GEMINI_API_KEY"):
            return {"result": self._heuristic_result(state, "Falta GEMINI_API_KEY; ")}
        try:
            verdict = self._verifier().invoke(self._build_prompt(state, candidates))
        except Exception as exc:
            return {
                "result": self._heuristic_result(
                    state, f"Verificación LLM no disponible ({type(exc).__name__}); "
                )
            }
        valid_ids = {candidate.incident_id for candidate in candidates}
        duplicate_ids = [cid for cid in verdict.duplicate_ids if cid in valid_ids]
        return {
            "result": DuplicateDetectionResult(
                is_duplicate=bool(duplicate_ids),
                duplicate_of=duplicate_ids,
                strategy="langgraph_semantic",
                rationale=verdict.rationale or "Veredicto del modelo sin justificación.",
                candidate_ids=[candidate.incident_id for candidate in candidates],
            )
        }

    def _fallback_heuristic(self, state: DuplicateDetectionState) -> DuplicateDetectionState:
        return {"result": self._heuristic_result(state, "Store semántico no disponible; ")}

    # --- Apoyo -------------------------------------------------------------------
    def _verifier(self):
        if self._structured_verifier is None:
            llm = ChatGoogleGenerativeAI(
                model=self._chat_model,
                temperature=0,
                request_timeout=self._request_timeout,
            )
            self._structured_verifier = llm.with_structured_output(_DuplicateVerdict)
        return self._structured_verifier

    @staticmethod
    def _build_prompt(
        state: DuplicateDetectionState, candidates: List[SimilarIncidentMatch]
    ) -> List[tuple]:
        lines = [
            f"Incidente nuevo: {state['incident_id']}",
            f"Título: {state['title']}",
            f"Reporte: {state['raw_text']}",
            f"Clave de duplicados: {state['duplicate_group_key']}",
            "",
            "Candidatos abiertos recuperados:",
        ]
        for candidate in candidates:
            lines.append(
                f"- id={candidate.incident_id} | componente={candidate.component} | "
                f"similitud={candidate.similarity_score:.3f} | titulo={candidate.title} | "
                f"snippet={candidate.snippet}"
            )
        lines.append("")
        lines.append("Devuelve solo los identificadores que sean duplicados reales.")
        return [("system", _SYSTEM_PROMPT), ("human", "\n".join(lines))]

    def _heuristic_result(
        self, state: DuplicateDetectionState, note: str = ""
    ) -> DuplicateDetectionResult:
        heuristic = self._heuristic.detect_open_duplicates(
            state["incident_id"],
            state["title"],
            state["raw_text"],
            state["duplicate_group_key"],
        )
        return DuplicateDetectionResult(
            is_duplicate=heuristic.is_duplicate,
            duplicate_of=heuristic.duplicate_of,
            strategy="heuristic_fallback",
            rationale=f"{note}{heuristic.rationale}",
            candidate_ids=heuristic.candidate_ids,
        )

    # --- DuplicateDetectorPort ----------------------------------------------------
    def detect_open_duplicates(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
    ) -> DuplicateDetectionResult:
        """Ejecuta el grafo y garantiza un veredicto (fallback heurístico ante cualquier fallo)."""
        state: DuplicateDetectionState = {
            "incident_id": incident_id,
            "title": title,
            "raw_text": raw_text,
            "duplicate_group_key": duplicate_group_key,
        }
        try:
            final = self._graph.invoke(state)
        except Exception as exc:
            return self._heuristic_result(
                state, f"Grafo de duplicados falló ({type(exc).__name__}); "
            )
        result = final.get("result")
        if result is None:
            return self._heuristic_result(state, "Grafo sin veredicto; ")
        return result
