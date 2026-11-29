"""Puertos secundarios (driven ports) del núcleo de IncidentOps.

Los adaptadores en ``src/adapters/outbound/`` implementan estos contratos; la capa de
aplicación solo conoce el ``Protocol`` y nunca un motor de base de datos concreto.
"""

from __future__ import annotations

from typing import List, Optional, Protocol, runtime_checkable

from src.domain.models import (
    DuplicateDetectionResult,
    Incident,
    IncidentStatus,
    SimilarIncidentMatch,
    TriageResult,
)


@runtime_checkable
class IncidentRepositoryPort(Protocol):
    """Contrato de persistencia de incidentes (SQLite, PostgreSQL o dobles de prueba)."""

    def save_incident(self, incident: Incident) -> None:
        """Inserta el incidente o lo reemplaza si ya existe el mismo ``incident_id``."""
        ...

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        """Devuelve el incidente o ``None`` si no existe."""
        ...

    def find_open_duplicates(
        self, duplicate_group_key: str, exclude_incident_id: Optional[str] = None
    ) -> List[Incident]:
        """Incidentes abiertos (``OPEN_STATUSES``) con la misma clave, ordenados por creación."""
        ...

    def list_active_incidents(self, component: Optional[str] = None) -> List[Incident]:
        """Incidentes activos (``ACTIVE_STATUSES``), opcionalmente filtrados por componente."""
        ...

    def check_health(self) -> bool:
        """``True`` si el motor responde a una consulta real (``SELECT 1``)."""
        ...


@runtime_checkable
class IncidentSemanticSearchPort(Protocol):
    """Contrato de indexación y búsqueda semántica de incidentes por similitud."""

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: IncidentStatus,
    ) -> None:
        """Indexa el reporte (o reemplaza su índice) para búsquedas de similitud."""
        ...

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> List[SimilarIncidentMatch]:
        """Incidentes más similares al texto, de mayor a menor ``similarity_score``."""
        ...


@runtime_checkable
class TriageClassifierPort(Protocol):
    """Contrato de clasificación de reportes (motor de reglas o agente con IA, ADR-005).

    Toda implementación MUST devolver siempre un ``TriageResult`` válido con ``strategy`` y
    ``similar_incident_ids``; las implementaciones con IA degradan al motor de reglas.
    """

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """Clasifica un reporte ya validado (``incident_id`` y ``raw_text`` no vacíos)."""
        ...


@runtime_checkable
class DuplicateDetectorPort(Protocol):
    """Contrato de detección de duplicados abiertos para un reporte entrante."""

    def detect_open_duplicates(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
    ) -> DuplicateDetectionResult:
        """Decide si el reporte duplica incidentes abiertos y con qué estrategia."""
        ...
