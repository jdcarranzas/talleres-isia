"""Selección del adaptador de persistencia a partir de ``DATABASE_URL`` (ADR-004).

- ``postgresql://...`` o ``postgres://...``  -> ``PostgresIncidentRepository``
- ``sqlite:///ruta.db`` / ``sqlite:///:memory:`` o variable ausente -> ``SQLiteIncidentRepository``

Los adaptadores primarios solo importan este módulo; nunca un repositorio concreto.
"""

from __future__ import annotations

import os
from typing import Optional

from src.adapters.outbound.observability import configure_mlflow_tracing
from src.application.ports import IncidentRepositoryPort
from src.application.services import IncidentService

DEFAULT_DATABASE_URL = "sqlite:///:memory:"


def resolve_database_url(database_url: Optional[str] = None) -> str:
    url = database_url if database_url is not None else os.environ.get("DATABASE_URL", "")
    return url.strip() or DEFAULT_DATABASE_URL


def create_repository(database_url: Optional[str] = None) -> IncidentRepositoryPort:
    url = resolve_database_url(database_url)
    if url.startswith(("postgresql://", "postgres://", "postgresql+psycopg://")):
        # Importación diferida: SQLite no exige tener psycopg cargado.
        from src.adapters.outbound.postgres_repository import PostgresIncidentRepository

        return PostgresIncidentRepository(url.replace("postgresql+psycopg://", "postgresql://", 1))
    if url.startswith("sqlite:///"):
        from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository

        return SQLiteIncidentRepository(url[len("sqlite:///"):] or ":memory:")
    raise ValueError(
        f"DATABASE_URL no soportada: '{url}'. Use 'sqlite:///...' o 'postgresql://...'."
    )


def create_incident_service(database_url: Optional[str] = None) -> IncidentService:
    """Compone el servicio con persistencia, clasificador de triaje, duplicados y búsqueda semántica.

    - Sin ``GEMINI_API_KEY`` -> ``RuleBasedTriageClassifier`` (``heuristic_fallback``) +
      ``HeuristicDuplicateDetector`` (deterministas).
    - SQLite con ``GEMINI_API_KEY`` -> ``LangGraphTriageAgent`` sin historial semántico +
      ``HeuristicDuplicateDetector``.
    - PostgreSQL con ``GEMINI_API_KEY`` -> ``PgVectorIncidentSemanticStore`` compartido por
      ``LangGraphTriageAgent`` y ``LangGraphDuplicateDetector`` (ADR-005).
    """
    configure_mlflow_tracing()
    url = resolve_database_url(database_url)
    repository = create_repository(url)
    from src.adapters.outbound.langgraph_duplicate_detector import HeuristicDuplicateDetector
    from src.adapters.outbound.langgraph_triage_agent import (
        LangGraphTriageAgent,
        RuleBasedTriageClassifier,
    )

    if not os.environ.get("GEMINI_API_KEY"):
        return IncidentService(
            repository,
            duplicate_detector=HeuristicDuplicateDetector(repository),
            triage_classifier=RuleBasedTriageClassifier(),
        )
    if not url.startswith(("postgresql://", "postgres://", "postgresql+psycopg://")):
        return IncidentService(
            repository,
            duplicate_detector=HeuristicDuplicateDetector(repository),
            triage_classifier=LangGraphTriageAgent(repository=repository),
        )

    from src.adapters.outbound.langgraph_duplicate_detector import LangGraphDuplicateDetector
    from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore

    semantic_store = PgVectorIncidentSemanticStore(
        url.replace("postgresql+psycopg://", "postgresql://", 1)
    )
    return IncidentService(
        repository,
        semantic_store=semantic_store,
        duplicate_detector=LangGraphDuplicateDetector(semantic_store, repository),
        triage_classifier=LangGraphTriageAgent(semantic_store, repository),
    )
