"""Siembra reproducible del corpus canónico de evaluación en el contenedor aislado ``db-eval``.

Cada corrida trunca ``incident_embeddings`` e ``incidents`` en ``db-eval`` (``:5433``,
base ``incidentops_eval``, perfil ``eval`` de ``docker-compose.yml``) y siembra exactamente los
8 incidentes base no duplicados de ``data/sample_incidents.json``. ``INC-1006`` (duplicado léxico
de ``INC-1001``) e ``INC-1008`` (duplicado parafraseado de ``INC-1003``) quedan fuera de la siembra:
se reservan como consultas entrantes del golden dataset.

La base operativa ``db`` (``:5432/incidentops``) nunca se toca: ``resolve_eval_database_url``
exige PostgreSQL, un nombre de BD terminado en ``_eval`` y un destino distinto de ``DATABASE_URL``.

Uso::

    docker compose --profile eval up -d db-eval
    uv run --env-file .env python -m evals.seed_corpus
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

from src.application.ports import IncidentRepositoryPort, IncidentSemanticSearchPort
from src.domain.models import Incident, SeverityLevel, TeamName

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SAMPLE_PATH = PROJECT_ROOT / "data" / "sample_incidents.json"

EVAL_DATABASE_URL_ENV = "EVAL_DATABASE_URL"
EVAL_DATABASE_SUFFIX = "_eval"
_POSTGRES_SCHEMES = ("postgresql", "postgres", "postgresql+psycopg")

EVAL_TABLES: Tuple[str, ...] = ("incident_embeddings", "incidents")
"""Tablas que se truncan en ``db-eval`` antes de cada siembra (orden irrelevante: un único TRUNCATE)."""

RESERVED_DUPLICATE_QUERY_IDS: Tuple[str, ...] = ("INC-1006", "INC-1008")
"""Duplicados reservados como consultas entrantes del golden dataset; nunca se siembran."""


@dataclass(frozen=True)
class CanonicalMetadata:
    """Metadatos limpios (verdad de referencia) de un incidente del corpus sembrado."""

    title: str
    component: str
    severity: SeverityLevel
    recommended_team: TeamName
    duplicate_group_key: str


CANONICAL_CORPUS: Dict[str, CanonicalMetadata] = {
    "INC-1001": CanonicalMetadata(
        "Gateway de pagos devuelve HTTP 502 en transacciones con tarjeta",
        "payments-gateway",
        "P0",
        "Backend-Core",
        "payments-gateway:http-502-outage",
    ),
    "INC-1002": CanonicalMetadata(
        "Cuenta de usuario bloqueada tras intentos fallidos de acceso",
        "auth-identity",
        "P2",
        "Security-IAM",
        "auth-identity:auth",
    ),
    "INC-1003": CanonicalMetadata(
        "Dashboard de reportes históricos lento con más de 10,000 órdenes",
        "reporting-api",
        "P2",
        "Data-DBA",
        "reporting-api:latency",
    ),
    "INC-1004": CanonicalMetadata(
        "Solicitud cosmética: color del botón de exportar CSV",
        "frontend-ui",
        "P3",
        "Platform-SRE",
        "frontend-ui:ui",
    ),
    "INC-1005": CanonicalMetadata(
        "Saturación del pool de conexiones en el nodo primario de PostgreSQL",
        "database-cluster",
        "P1",
        "Data-DBA",
        "database-cluster:connection_pool",
    ),
    "INC-1007": CanonicalMetadata(
        "Fuga multi-tenant: facturas de otra organización vía company_id en reporte PDF",
        "reporting-api",
        "P0",
        "Security-IAM",
        "reporting-api:tenant_leak",
    ),
    "INC-1009": CanonicalMetadata(
        "Exportación mensual a Excel tarda ~20 segundos",
        "reporting-api",
        "P2",
        "Data-DBA",
        "reporting-api:export_latency",
    ),
    "INC-1010": CanonicalMetadata(
        "Certificado TLS de staging vence en 14 días",
        "infra-certificates",
        "P3",
        "Platform-SRE",
        "infra-certificates:cert_expiry",
    ),
}

CANONICAL_INCIDENT_IDS: Tuple[str, ...] = tuple(CANONICAL_CORPUS)
"""Los 8 incidentes base no duplicados, en el orden de ``data/sample_incidents.json``."""


class EvalEnvironmentError(ValueError):
    """Configuración de evaluación inválida o insegura (p. ej. apuntaría a la BD operativa)."""


# --- Guarda de seguridad ----------------------------------------------------------
def _database_target(url: str) -> Tuple[str, str, int, str]:
    """Identidad física ``(scheme, host, port, dbname)`` de una URL PostgreSQL."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "localhost").lower()
    if host in {"127.0.0.1", "::1"}:
        host = "localhost"
    port = parts.port or 5432
    dbname = parts.path.lstrip("/")
    return scheme, host, port, dbname


def resolve_eval_database_url(env: Optional[Mapping[str, str]] = None) -> str:
    """Devuelve ``EVAL_DATABASE_URL`` solo si apunta a una BD de evaluación aislada y segura.

    Reglas (cualquier incumplimiento lanza ``EvalEnvironmentError``):

    1. ``EVAL_DATABASE_URL`` está definida y no vacía.
    2. El esquema es PostgreSQL (``postgresql://``, ``postgres://`` o ``postgresql+psycopg://``).
    3. El nombre de la base de datos termina en ``_eval`` (bloquea ``incidentops``).
    4. Nunca coincide con ``DATABASE_URL`` (ni textual ni físicamente: host, puerto y BD).
    """
    environ = os.environ if env is None else env
    raw = (environ.get(EVAL_DATABASE_URL_ENV) or "").strip()
    if not raw:
        raise EvalEnvironmentError(
            f"{EVAL_DATABASE_URL_ENV} no está definida. Ejemplo: "
            "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval"
        )

    try:
        scheme, host, port, dbname = _database_target(raw)
    except ValueError as exc:  # puerto no numérico, etc.
        raise EvalEnvironmentError(f"{EVAL_DATABASE_URL_ENV} no es una URL válida: {exc}") from exc

    if scheme not in _POSTGRES_SCHEMES:
        raise EvalEnvironmentError(
            f"{EVAL_DATABASE_URL_ENV} debe usar PostgreSQL (pgvector); esquema recibido: '{scheme}'."
        )
    if not dbname or not dbname.endswith(EVAL_DATABASE_SUFFIX):
        raise EvalEnvironmentError(
            f"{EVAL_DATABASE_URL_ENV} debe apuntar a una BD cuyo nombre termine en "
            f"'{EVAL_DATABASE_SUFFIX}' (p. ej. incidentops_eval); recibido: '{dbname or '<vacío>'}'."
        )

    operational = (environ.get("DATABASE_URL") or "").strip()
    if operational:
        if raw == operational:
            raise EvalEnvironmentError(
                f"{EVAL_DATABASE_URL_ENV} no puede coincidir con DATABASE_URL (base operativa)."
            )
        try:
            operational_target = _database_target(operational)
        except ValueError:
            operational_target = None
        if operational_target is not None and operational_target[1:] == (host, port, dbname):
            raise EvalEnvironmentError(
                f"{EVAL_DATABASE_URL_ENV} apunta físicamente a la misma BD que DATABASE_URL "
                f"({host}:{port}/{dbname})."
            )

    return raw.replace("postgresql+psycopg://", "postgresql://", 1)


# --- Reinicio reproducible ----------------------------------------------------------
def reset_eval_tables(eval_dsn: str) -> List[str]:
    """Trunca ``incident_embeddings`` e ``incidents`` en ``db-eval`` si existen.

    Revalida el DSN con la guarda de seguridad (el nombre debe terminar en ``_eval``) y devuelve
    las tablas efectivamente truncadas. Las tablas ausentes (primera corrida) se omiten.
    """
    resolve_eval_database_url({**os.environ, EVAL_DATABASE_URL_ENV: eval_dsn})

    import psycopg

    with psycopg.connect(eval_dsn, connect_timeout=5) as conn:
        existing = [
            table
            for table in EVAL_TABLES
            if conn.execute("SELECT to_regclass(%s)", (f"public.{table}",)).fetchone()[0] is not None
        ]
        if existing:
            conn.execute(f"TRUNCATE TABLE {', '.join(existing)}")
    return existing


# --- Carga y siembra del corpus -------------------------------------------------------
def load_canonical_reports(sample_path: Path = DEFAULT_SAMPLE_PATH) -> List[Dict[str, str]]:
    """Carga ``sample_incidents.json`` y devuelve exactamente los 8 reportes canónicos.

    Excluye ``INC-1006`` e ``INC-1008``; falla si falta alguno de los 8 IDs esperados.
    """
    with Path(sample_path).open(encoding="utf-8") as handle:
        reports = json.load(handle)

    selected = [
        report
        for report in reports
        if report["id"] in CANONICAL_CORPUS and report["id"] not in RESERVED_DUPLICATE_QUERY_IDS
    ]
    found = [report["id"] for report in selected]
    if sorted(found) != sorted(CANONICAL_INCIDENT_IDS):
        missing = sorted(set(CANONICAL_INCIDENT_IDS) - set(found))
        raise EvalEnvironmentError(
            f"{sample_path} no contiene el corpus canónico completo; faltan: {missing}"
        )
    return selected


def load_seed_corpus(sample_path: Path = DEFAULT_SAMPLE_PATH) -> List[Incident]:
    """Los 8 ``Incident`` canónicos (sin ``INC-1006`` ni ``INC-1008``) listos para sembrar."""
    return [build_canonical_incident(report) for report in load_canonical_reports(sample_path)]


def build_canonical_incident(report: Mapping[str, str]) -> Incident:
    """Construye el ``Incident`` con metadatos canónicos limpios y ``status="OPEN"``."""
    meta = CANONICAL_CORPUS[report["id"]]
    return Incident(
        incident_id=report["id"],
        title=meta.title,
        component=meta.component,
        severity=meta.severity,
        status="OPEN",
        created_at=datetime.fromisoformat(report["created_at"]),
        recommended_team=meta.recommended_team,
        duplicate_group_key=meta.duplicate_group_key,
    )


def seed_eval_corpus(
    repository: IncidentRepositoryPort,
    semantic_store: Optional[IncidentSemanticSearchPort] = None,
    sample_path: Path = DEFAULT_SAMPLE_PATH,
) -> List[str]:
    """Persiste (y opcionalmente indexa) los 8 incidentes canónicos; devuelve sus IDs.

    Inyectable: las pruebas offline pasan un repositorio SQLite en memoria y un doble del store.
    """
    seeded: List[str] = []
    for report in load_canonical_reports(sample_path):
        incident = build_canonical_incident(report)
        repository.save_incident(incident)
        if semantic_store is not None:
            semantic_store.index_incident(
                incident_id=incident.incident_id,
                title=incident.title,
                raw_text=report["raw_text"],
                component=incident.component,
                status=incident.status,
            )
        seeded.append(incident.incident_id)
    return seeded


def prepare_eval_environment(sample_path: Path = DEFAULT_SAMPLE_PATH) -> List[str]:
    """Valida ``EVAL_DATABASE_URL``, limpia ``db-eval`` y siembra los 8 incidentes con pgvector."""
    from src.adapters.outbound.factory import create_repository
    from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore

    eval_dsn = resolve_eval_database_url()
    reset_eval_tables(eval_dsn)
    repository = create_repository(eval_dsn)
    semantic_store = PgVectorIncidentSemanticStore(dsn=eval_dsn)
    return seed_eval_corpus(repository, semantic_store, sample_path)


def main() -> int:
    """``uv run --env-file .env python -m evals.seed_corpus``."""
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key or api_key.startswith("reemplaza_"):
        print(
            "GEMINI_API_KEY no está configurada: se necesita para generar los embeddings.",
            file=sys.stderr,
        )
        return 2
    try:
        eval_dsn = resolve_eval_database_url()
        seeded = prepare_eval_environment()
    except EvalEnvironmentError as exc:
        print(f"Entorno de evaluación inválido: {exc}", file=sys.stderr)
        return 2

    _, host, port, dbname = _database_target(eval_dsn)
    print(f"Corpus canónico indexado en db-eval ({host}:{port}/{dbname}): {len(seeded)} incidentes")
    for incident_id in seeded:
        print(f"  - {incident_id}  {CANONICAL_CORPUS[incident_id].duplicate_group_key}")
    print(f"Reservados como consultas de duplicación: {', '.join(RESERVED_DUPLICATE_QUERY_IDS)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
