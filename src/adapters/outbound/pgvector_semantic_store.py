"""Adaptador secundario pgvector de ``IncidentSemanticSearchPort``.

Almacena un embedding por incidente en PostgreSQL con la extensión ``vector`` y busca
similitud por distancia coseno. El esquema se crea de forma perezosa en el primer uso:
``CREATE EXTENSION IF NOT EXISTS vector`` se confirma (``commit``) antes de registrar los
adaptadores de psycopg con ``register_vector``, tal como exige pgvector.

El proveedor de embeddings es inyectable; si se omite se usa
``GoogleGenerativeAIEmbeddings`` con ``GEMINI_EMBEDDING_MODEL`` (por defecto
``gemini-embedding-001``) y ``GEMINI_API_KEY``, en 768 dimensiones.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, List, Optional, Protocol, Sequence

import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import DictRow, dict_row

from src.domain.models import OPEN_STATUSES, IncidentStatus, SimilarIncidentMatch

EMBEDDING_DIMENSIONS = 768
DEFAULT_EMBEDDING_MODEL = "gemini-embedding-001"
_SNIPPET_LENGTH = 200

_DDL_TABLE = f"""
CREATE TABLE IF NOT EXISTS incident_embeddings (
    incident_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    component TEXT NOT NULL,
    status TEXT NOT NULL,
    embedding vector({EMBEDDING_DIMENSIONS}) NOT NULL
)
"""

_DDL_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_incident_embeddings_hnsw "
    "ON incident_embeddings USING hnsw (embedding vector_cosine_ops)"
)

_UPSERT = """
INSERT INTO incident_embeddings (incident_id, title, raw_text, component, status, embedding)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (incident_id) DO UPDATE SET
    title = EXCLUDED.title,
    raw_text = EXCLUDED.raw_text,
    component = EXCLUDED.component,
    status = EXCLUDED.status,
    embedding = EXCLUDED.embedding
"""

_SEARCH = """
SELECT incident_id, title, component, status, raw_text,
       1 - (embedding <=> %(embedding)s::vector) AS similarity_score
FROM incident_embeddings
WHERE 1 - (embedding <=> %(embedding)s::vector) >= %(min_similarity)s
  AND (%(statuses)s::text[] IS NULL OR status = ANY(%(statuses)s::text[]))
  AND (%(exclude_id)s::text IS NULL OR incident_id <> %(exclude_id)s::text)
ORDER BY embedding <=> %(embedding)s::vector
LIMIT %(limit)s
"""


class EmbeddingProvider(Protocol):
    """Contrato mínimo de un proveedor de embeddings (LangChain u otro)."""

    def embed_query(self, text: str) -> Sequence[float]:
        """Vector del texto de consulta."""
        ...

    def embed_documents(self, texts: List[str]) -> Sequence[Sequence[float]]:
        """Vectores de los documentos a indexar."""
        ...


def _embedding_model_name() -> str:
    model = os.environ.get("GEMINI_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL).strip()
    if not model:
        model = DEFAULT_EMBEDDING_MODEL
    return model if model.startswith("models/") else f"models/{model}"


def _default_embeddings() -> EmbeddingProvider:
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    options: Dict[str, Any] = {
        "model": _embedding_model_name(),
        "output_dimensionality": EMBEDDING_DIMENSIONS,
    }
    api_key = os.environ.get("GEMINI_API_KEY")
    if api_key:
        options["api_key"] = api_key
    return GoogleGenerativeAIEmbeddings(**options)


def _snippet(raw_text: str) -> str:
    collapsed = " ".join(raw_text.split())
    if len(collapsed) <= _SNIPPET_LENGTH:
        return collapsed
    return collapsed[:_SNIPPET_LENGTH].rstrip() + "…"


class PgVectorIncidentSemanticStore:
    """Implementación de ``IncidentSemanticSearchPort`` sobre PostgreSQL + pgvector."""

    def __init__(
        self,
        dsn: str,
        embeddings: Optional[EmbeddingProvider] = None,
        connect_timeout: int = 5,
    ) -> None:
        self._dsn = dsn
        self._embeddings = embeddings
        self._connect_timeout = connect_timeout
        self._schema_ready = False
        self._lock = threading.Lock()

    @property
    def embeddings(self) -> EmbeddingProvider:
        if self._embeddings is None:
            self._embeddings = _default_embeddings()
        return self._embeddings

    def _ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._lock:
            if self._schema_ready:
                return
            with psycopg.connect(self._dsn, connect_timeout=self._connect_timeout) as conn:
                conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
                conn.commit()
                register_vector(conn)
                conn.execute(_DDL_TABLE)  # type: ignore[arg-type]  # f-string con una constante entera
                conn.execute(_DDL_INDEX)
            self._schema_ready = True

    def _connect(self) -> psycopg.Connection[DictRow]:
        self._ensure_schema()
        conn = psycopg.Connection[DictRow].connect(
            self._dsn, row_factory=dict_row, connect_timeout=self._connect_timeout
        )
        register_vector(conn)
        return conn

    def _embed(self, text: str) -> List[float]:
        vector = [float(value) for value in self.embeddings.embed_query(text)]
        if len(vector) != EMBEDDING_DIMENSIONS:
            raise ValueError(
                f"El proveedor de embeddings devolvió {len(vector)} dimensiones; "
                f"se esperaban {EMBEDDING_DIMENSIONS}."
            )
        return vector

    def _embed_document(self, text: str) -> List[float]:
        vectors = self.embeddings.embed_documents([text])
        vector = [float(value) for value in vectors[0]]
        if len(vector) != EMBEDDING_DIMENSIONS:
            raise ValueError(
                f"El proveedor de embeddings devolvió {len(vector)} dimensiones; "
                f"se esperaban {EMBEDDING_DIMENSIONS}."
            )
        return vector

    # --- IncidentSemanticSearchPort ---------------------------------------------
    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: IncidentStatus,
    ) -> None:
        """Indexa el reporte y su embedding coseno, reemplazando el previo si existía."""
        embedding = self._embed_document(raw_text)
        with self._connect() as conn:
            conn.execute(_UPSERT, (incident_id, title, raw_text, component, status, embedding))

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> List[SimilarIncidentMatch]:
        """Incidentes más similares por coseno, filtrando estado abierto y exclusiones."""
        params = {
            "embedding": self._embed(query_text),
            "min_similarity": min_similarity,
            "statuses": list(OPEN_STATUSES) if only_open else None,
            "exclude_id": exclude_incident_id or None,
            "limit": limit,
        }
        with self._connect() as conn:
            rows = conn.execute(_SEARCH, params).fetchall()

        return [
            SimilarIncidentMatch(
                incident_id=row["incident_id"],
                title=row["title"],
                component=row["component"],
                status=row["status"],
                similarity_score=float(row["similarity_score"]),
                snippet=_snippet(row["raw_text"]),
            )
            for row in rows
        ]
