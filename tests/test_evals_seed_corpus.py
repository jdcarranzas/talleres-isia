"""Aceptación BDD (offline) de la siembra del corpus canónico de evaluación (evals/seed_corpus.py)."""

from __future__ import annotations

from typing import List, Tuple

import pytest

from evals.seed_corpus import (
    CANONICAL_INCIDENT_IDS,
    EvalEnvironmentError,
    resolve_eval_database_url,
    seed_eval_corpus,
)
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository

EVAL_URL = "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval"
OPERATIONAL_URL = "postgresql://incidentops:incidentops@localhost:5432/incidentops"


class RecordingSemanticStore:
    """Doble en memoria de IncidentSemanticSearchPort: registra lo indexado."""

    def __init__(self) -> None:
        self.indexed: List[Tuple[str, str, str, str]] = []

    def index_incident(self, incident_id, title, raw_text, component, status) -> None:
        self.indexed.append((incident_id, raw_text, component, status))

    def search_similar(self, *args, **kwargs):  # pragma: no cover - no se usa
        return []


def test_resolve_accepts_isolated_eval_database() -> None:
    # Given EVAL_DATABASE_URL apunta a db-eval y DATABASE_URL a la base operativa
    env = {"EVAL_DATABASE_URL": EVAL_URL, "DATABASE_URL": OPERATIONAL_URL}
    # When se resuelve / Then se acepta tal cual
    assert resolve_eval_database_url(env) == EVAL_URL


@pytest.mark.parametrize(
    "eval_url",
    [
        "",
        "sqlite:///incidentops_eval.db",
        OPERATIONAL_URL,
        "postgresql://incidentops:incidentops@localhost:5433/incidentops",
        "postgresql://otro:secreto@127.0.0.1:5432/incidentops",
    ],
)
def test_resolve_blocks_unsafe_targets(eval_url: str) -> None:
    # Given una EVAL_DATABASE_URL ausente, no PostgreSQL o hacia la BD operativa 'incidentops'
    env = {"EVAL_DATABASE_URL": eval_url, "DATABASE_URL": OPERATIONAL_URL}
    # When / Then la guarda de seguridad la rechaza
    with pytest.raises(EvalEnvironmentError):
        resolve_eval_database_url(env)


def test_resolve_blocks_eval_url_equal_to_database_url() -> None:
    # Given DATABASE_URL apunta (por error) a la misma BD _eval
    env = {"EVAL_DATABASE_URL": EVAL_URL, "DATABASE_URL": EVAL_URL.replace("localhost", "127.0.0.1")}
    # When / Then se rechaza aunque el nombre termine en _eval
    with pytest.raises(EvalEnvironmentError):
        resolve_eval_database_url(env)


def test_seed_eval_corpus_seeds_exactly_the_8_canonical_incidents() -> None:
    # Given un repositorio en memoria y un doble del store semántico
    repository = SQLiteIncidentRepository(":memory:")
    store = RecordingSemanticStore()

    # When se siembra el corpus de evaluación
    seeded = seed_eval_corpus(repository, store)

    # Then se siembran e indexan exactamente los 8 canónicos, sin INC-1006 ni INC-1008
    assert seeded == list(CANONICAL_INCIDENT_IDS)
    assert len(seeded) == 8
    assert {"INC-1006", "INC-1008"}.isdisjoint(seeded)
    assert [entry[0] for entry in store.indexed] == seeded
    assert repository.get_incident("INC-1006") is None
    assert repository.get_incident("INC-1008") is None

    # And INC-1001 conserva la clave canónica de las Semanas 2 y 3, abierto
    inc_1001 = repository.get_incident("INC-1001")
    assert inc_1001 is not None
    assert inc_1001.duplicate_group_key == "payments-gateway:http-502-outage"
    assert (inc_1001.severity, inc_1001.recommended_team, inc_1001.status) == (
        "P0", "Backend-Core", "OPEN"
    )
    assert all(repository.get_incident(i).status == "OPEN" for i in seeded)


def test_seed_eval_corpus_is_idempotent_without_semantic_store() -> None:
    # Given una siembra previa
    repository = SQLiteIncidentRepository(":memory:")
    seed_eval_corpus(repository)
    # When se vuelve a sembrar / Then se obtienen los mismos 8 IDs (upsert)
    assert seed_eval_corpus(repository) == list(CANONICAL_INCIDENT_IDS)
