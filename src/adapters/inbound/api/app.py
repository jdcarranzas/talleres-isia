"""Adaptador primario REST (FastAPI). Delega toda la lógica en ``IncidentService``.

Ejecución local:  uv run uvicorn --factory src.adapters.inbound.api.app:create_app --port 8000
"""

from __future__ import annotations

import hmac
import os
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.responses import JSONResponse

from src.adapters.inbound.api.schemas import (
    ActiveIncidentsSummaryResponse,
    CreateIncidentRequest,
    HealthResponse,
    IncidentCreatedResponse,
    LivenessResponse,
    SLAEvaluationResponse,
    TriageRequest,
    TriageResponse,
)
from src.adapters.outbound.factory import create_incident_service
from src.application.services import IncidentNotFoundError, IncidentService, ValidationError


def _verify_optional_api_key(x_api_key: Optional[str] = Header(default=None)) -> None:
    """Exige ``X-API-Key`` solo si ``INCIDENTOPS_API_KEY`` tiene valor; compara en tiempo constante."""
    expected = os.environ.get("INCIDENTOPS_API_KEY", "").strip()
    if expected and not hmac.compare_digest((x_api_key or "").encode(), expected.encode()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="X-API-Key ausente o inválida.")


def create_app(service: Optional[IncidentService] = None) -> FastAPI:
    """Construye la aplicación; sin ``service`` explícito compone el servicio con ``factory``
    (persistencia por ``DATABASE_URL`` y clasificador de triaje según ``GEMINI_API_KEY``)."""
    svc = service or create_incident_service()
    app = FastAPI(title="IncidentOps API", version="0.2.0")
    # Toda ruta de este router nace protegida; /health y /ready quedan fuera para los healthchecks.
    api = APIRouter(dependencies=[Depends(_verify_optional_api_key)])

    @app.exception_handler(ValidationError)
    async def _validation_error(_, exc: ValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(Exception)
    async def _unexpected_error(_, __: Exception) -> JSONResponse:
        # Starlette vuelve a lanzar la excepción tras responder: el detalle queda en el log del servidor.
        return JSONResponse(
            status_code=500, content={"detail": "Error interno inesperado al procesar la solicitud."}
        )

    @api.post("/api/v1/incidents/triage", response_model=TriageResponse)
    def triage(body: TriageRequest) -> TriageResponse:
        return TriageResponse.from_result(svc.triage_incident(body.incident_id, body.raw_text))

    @api.get("/api/v1/incidents/summary", response_model=ActiveIncidentsSummaryResponse)
    def summary(
        component: Optional[str] = Query(default=None),
        reference_time: Optional[datetime] = Query(default=None),
    ) -> ActiveIncidentsSummaryResponse:
        return ActiveIncidentsSummaryResponse.from_summary(
            svc.get_active_incidents_summary(component, reference_time)
        )

    @api.post(
        "/api/v1/incidents",
        response_model=IncidentCreatedResponse,
        status_code=status.HTTP_201_CREATED,
    )
    def create_incident(body: CreateIncidentRequest) -> IncidentCreatedResponse:
        registration = svc.create_incident(
            title=body.title,
            raw_text=body.raw_text,
            incident_id=body.incident_id,
            created_at=body.created_at,
            status=body.status,
        )
        return IncidentCreatedResponse.from_registration(registration)

    @api.get("/api/v1/incidents/{incident_id}/sla", response_model=SLAEvaluationResponse)
    def incident_sla(
        incident_id: str, reference_time: Optional[datetime] = Query(default=None)
    ) -> SLAEvaluationResponse:
        try:
            evaluation = svc.evaluate_incident_sla(incident_id, reference_time)
        except IncidentNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return SLAEvaluationResponse.from_evaluation(evaluation)

    @app.get("/health", response_model=LivenessResponse)
    def health() -> LivenessResponse:
        """Liveness: el proceso responde. No consulta la base (ADR-008)."""
        return LivenessResponse()

    @app.get("/ready", response_model=HealthResponse, responses={503: {"model": HealthResponse}})
    def ready() -> JSONResponse:
        """Readiness: la base responde y el servicio puede recibir tráfico."""
        healthy = svc.check_health()
        body = HealthResponse.from_flag(healthy).model_dump()
        code = status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(status_code=code, content=body)

    app.include_router(api)
    return app
