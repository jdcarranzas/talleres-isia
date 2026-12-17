"""Semana 4 · Suite de evals de duplicados: aceptación BDD 100 % offline.

Sin Gemini, sin Docker y sin servidor MLflow: repositorios y stores en memoria, scorers invocados
directamente y el juez solo se construye (``make_judge`` no hace llamadas de red al crearse).
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from typing import Dict, List, Optional

import pytest

from evals.inspect_eval import CaseDetail, FeedbackDetail, RunReport, render_experiment_markdown
from evals.run_dedup_eval import DATASET_PATH, INPUT_KEYS, load_dedup_dataset
from evals.scorers.dedup_scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.seed_corpus import (
    CANONICAL_INCIDENT_IDS,
    load_seed_corpus,
    resolve_eval_database_url,
    seed_eval_corpus,
)
from src.domain.models import Incident

EVAL_URL = "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval"
OPERATIONAL_URL = "postgresql://incidentops:incidentops@localhost:5432/incidentops"
EXPECTED_SEED_IDS = [
    "INC-1001",
    "INC-1002",
    "INC-1003",
    "INC-1004",
    "INC-1005",
    "INC-1007",
    "INC-1009",
    "INC-1010",
]
CATEGORIES = {"lexical_duplicate", "paraphrased_duplicate", "false_positive_trap", "unique_incident"}


# --- Dobles en memoria ------------------------------------------------------------
class FakeRepository:
    """Doble de IncidentRepositoryPort que guarda en un diccionario."""

    def __init__(self) -> None:
        self.saved: Dict[str, Incident] = {}

    def save_incident(self, incident: Incident) -> None:
        self.saved[incident.incident_id] = incident

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        return self.saved.get(incident_id)

    def find_open_duplicates(self, duplicate_group_key, exclude_incident_id=None) -> List[Incident]:
        return []

    def list_active_incidents(self, component=None) -> List[Incident]:
        return list(self.saved.values())

    def check_health(self) -> bool:
        return True


class FakeSemanticStore:
    """Doble de IncidentSemanticSearchPort: registra lo indexado sin embeddings."""

    def __init__(self) -> None:
        self.indexed: Dict[str, Dict[str, str]] = {}

    def index_incident(self, incident_id, title, raw_text, component, status) -> None:
        self.indexed[incident_id] = {
            "title": title,
            "raw_text": raw_text,
            "component": component,
            "status": status,
        }

    def search_similar(
        self, query_text, limit=5, only_open=True, exclude_incident_id=None, min_similarity=0.45
    ):
        return []


# --- Corpus sembrado --------------------------------------------------------------
def test_load_seed_corpus_returns_the_8_canonical_incidents_without_reserved_duplicates() -> None:
    # Given data/sample_incidents.json con INC-1001..INC-1010
    # When se carga el corpus de siembra
    corpus = load_seed_corpus()
    ids = [incident.incident_id for incident in corpus]

    # Then son exactamente los 8 canónicos, sin INC-1006 ni INC-1008
    assert ids == EXPECTED_SEED_IDS
    assert "INC-1006" not in ids and "INC-1008" not in ids
    # And con metadatos limpios y abiertos
    assert all(incident.status == "OPEN" for incident in corpus)
    assert all(incident.title and incident.component and incident.recommended_team for incident in corpus)
    by_id = {incident.incident_id: incident for incident in corpus}
    assert by_id["INC-1001"].duplicate_group_key == "payments-gateway:http-502-outage"
    assert by_id["INC-1001"].created_at == datetime(2026, 11, 5, 8, 15)


def test_seed_eval_corpus_with_in_memory_fakes() -> None:
    # Given un repositorio y un store semántico falsos
    repository, store = FakeRepository(), FakeSemanticStore()

    # When se siembra el corpus
    seeded = seed_eval_corpus(repository, store)

    # Then ambos reciben exactamente los 8 incidentes canónicos
    assert seeded == EXPECTED_SEED_IDS == list(CANONICAL_INCIDENT_IDS)
    assert sorted(repository.saved) == sorted(EXPECTED_SEED_IDS)
    assert sorted(store.indexed) == sorted(EXPECTED_SEED_IDS)
    # And el store indexa el texto original del reporte
    assert "HTTP 502" in store.indexed["INC-1001"]["raw_text"]
    assert store.indexed["INC-1003"]["status"] == "OPEN"


def test_seed_eval_corpus_without_semantic_store_only_persists() -> None:
    repository = FakeRepository()
    assert seed_eval_corpus(repository) == EXPECTED_SEED_IDS
    assert len(repository.saved) == 8


# --- Guarda de seguridad de EVAL_DATABASE_URL ---------------------------------------
def test_resolve_eval_database_url_accepts_db_eval(monkeypatch: pytest.MonkeyPatch) -> None:
    # Given EVAL_DATABASE_URL apunta a db-eval y DATABASE_URL a la base operativa
    monkeypatch.setenv("EVAL_DATABASE_URL", EVAL_URL)
    monkeypatch.setenv("DATABASE_URL", OPERATIONAL_URL)
    # When / Then se acepta
    assert resolve_eval_database_url() == EVAL_URL


@pytest.mark.parametrize(
    "eval_url",
    [
        "",
        "   ",
        OPERATIONAL_URL,
        "postgresql://incidentops:incidentops@localhost:5433/incidentops",
        "postgresql://otro:otra@127.0.0.1:5432/incidentops",
        "sqlite:///incidentops_eval.db",
    ],
    ids=["vacia", "espacios", "operativa", "operativa-en-5433", "operativa-otro-host", "no-postgres"],
)
def test_resolve_eval_database_url_rejects_unsafe_targets(
    monkeypatch: pytest.MonkeyPatch, eval_url: str
) -> None:
    # Given EVAL_DATABASE_URL vacía o apuntando a la base operativa 'incidentops'
    monkeypatch.setenv("EVAL_DATABASE_URL", eval_url)
    monkeypatch.setenv("DATABASE_URL", OPERATIONAL_URL)
    # When / Then se rechaza con ValueError
    with pytest.raises(ValueError):
        resolve_eval_database_url()


def test_resolve_eval_database_url_rejects_missing_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVAL_DATABASE_URL", raising=False)
    with pytest.raises(ValueError):
        resolve_eval_database_url()


def test_resolve_eval_database_url_rejects_same_target_as_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given DATABASE_URL apunta, por error, a la misma BD *_eval
    monkeypatch.setenv("EVAL_DATABASE_URL", EVAL_URL)
    monkeypatch.setenv("DATABASE_URL", EVAL_URL)
    with pytest.raises(ValueError):
        resolve_eval_database_url()


# --- Golden dataset ------------------------------------------------------------------
def test_golden_dataset_has_8_valid_balanced_cases() -> None:
    # Given evals/datasets/dedup_golden.json
    cases = json.loads(DATASET_PATH.read_text(encoding="utf-8"))

    # Then 8 casos, 2 por cada una de las 4 categorías y case_id únicos
    assert len(cases) == 8
    assert Counter(case["category"] for case in cases) == {category: 2 for category in CATEGORIES}
    assert len({case["case_id"] for case in cases}) == 8

    for case in cases:
        # And cada caso respeta exactamente la estructura acordada
        assert set(case) == {"case_id", "category", "inputs", "expectations"}
        assert set(case["inputs"]) == set(INPUT_KEYS)
        assert all(isinstance(case["inputs"][key], str) and case["inputs"][key] for key in INPUT_KEYS)
        expectations = case["expectations"]
        assert set(expectations) == {"is_duplicate", "duplicate_of", "expected_agent_strategy", "notes"}
        assert isinstance(expectations["is_duplicate"], bool)
        # And la decisión es coherente con duplicate_of
        assert expectations["is_duplicate"] == bool(expectations["duplicate_of"])
        assert expectations["expected_agent_strategy"] in {
            "langgraph_semantic_agent",
            "semantic_short_circuit",
        }
        # And nunca se esperan duplicados de los incidentes reservados (no sembrados)
        assert set(expectations["duplicate_of"]) <= set(EXPECTED_SEED_IDS)

    # And los duplicados reservados se evalúan como consultas entrantes
    incoming = {case["inputs"]["incident_id"] for case in cases}
    assert {"INC-1006", "INC-1008"} <= incoming


def test_load_dedup_dataset_shapes_records_for_mlflow() -> None:
    records = load_dedup_dataset()
    assert len(records) == 8
    assert all(set(record) == {"inputs", "expectations"} for record in records)


# --- Scorers deterministas ------------------------------------------------------------
@pytest.mark.parametrize(
    ("outputs", "expectations", "expected"),
    [
        (
            {"is_duplicate": True, "duplicate_of": ["INC-1001"]},
            {"is_duplicate": True, "duplicate_of": ["INC-1001"]},
            "yes",
        ),
        ({"is_duplicate": False, "duplicate_of": []}, {"is_duplicate": False, "duplicate_of": []}, "yes"),
        (
            {"is_duplicate": True, "duplicate_of": ["INC-1001", "INC-1003"]},
            {"is_duplicate": True, "duplicate_of": ["INC-1001"]},
            "no",
        ),
        (
            {"is_duplicate": True, "duplicate_of": ["INC-1001"]},
            {"is_duplicate": False, "duplicate_of": []},
            "no",
        ),
    ],
    ids=["duplicado-exacto", "unico-exacto", "sobra-id", "falso-positivo"],
)
def test_duplicate_decision_exact(outputs: dict, expectations: dict, expected: str) -> None:
    feedback = duplicate_decision_exact(outputs=outputs, expectations=expectations)
    assert feedback.value == expected
    assert "is_duplicate" in feedback.rationale and "duplicate_of" in feedback.rationale


@pytest.mark.parametrize(
    ("strategy", "expected_strategy", "expected"),
    [
        ("langgraph_semantic", "langgraph_semantic_agent", "yes"),
        ("semantic_short_circuit", "semantic_short_circuit", "yes"),
        ("heuristic_fallback", "langgraph_semantic_agent", "no"),
        ("heuristic_fallback", "semantic_short_circuit", "no"),
        ("semantic_short_circuit", "langgraph_semantic_agent", "no"),
        ("langgraph_semantic", "semantic_short_circuit", "no"),
        ("heuristic", "langgraph_semantic_agent", "no"),
    ],
)
def test_short_circuit_strategy(strategy: str, expected_strategy: str, expected: str) -> None:
    feedback = short_circuit_strategy(
        outputs={"strategy": strategy}, expectations={"expected_agent_strategy": expected_strategy}
    )
    assert feedback.value == expected
    assert feedback.rationale


# --- Juez LLM (solo construcción, sin red) ---------------------------------------------
def test_build_dedup_rationale_judge_uses_gemini_uri_without_network() -> None:
    # When se construye el juez / Then no hay llamadas de red (GEMINI_API_KEY eliminada por conftest)
    judge = build_dedup_rationale_judge(judge_model="gemini-2.5-flash")
    assert judge.name == "dedup_rationale_groundedness"
    assert judge.model == "gemini:/gemini-2.5-flash"
    # And su media se registra como métrica de la corrida
    assert judge.aggregations == ["mean"]


def test_build_dedup_rationale_judge_reads_env_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_JUDGE_MODEL", raising=False)
    assert build_dedup_rationale_judge().model == "gemini:/gemini-2.5-flash"
    monkeypatch.setenv("GEMINI_JUDGE_MODEL", "gemini-2.5-pro")
    assert build_dedup_rationale_judge().model == "gemini:/gemini-2.5-pro"


# --- Reporte Markdown ----------------------------------------------------------------
def _case(incident_id: str, decision: str) -> CaseDetail:
    return CaseDetail(
        inputs={
            "incident_id": incident_id,
            "title": f"Título {incident_id}",
            "raw_text": "...",
            "duplicate_group_key": "payments-gateway:http-502-outage",
        },
        outputs={
            "is_duplicate": True,
            "duplicate_of": ["INC-1001"],
            "strategy": "langgraph_semantic",
            "rationale": "Misma caída HTTP 502 del gateway de pagos.",
            "candidate_ids": ["INC-1001"],
        },
        expectations={
            "is_duplicate": True,
            "duplicate_of": ["INC-1001"],
            "expected_agent_strategy": "langgraph_semantic_agent",
        },
        feedbacks=[
            FeedbackDetail("duplicate_decision_exact", decision, "duplicate_of coincide"),
            FeedbackDetail("dedup_rationale_groundedness", "yes", "Cita el 502 real | sin alucinar"),
        ],
    )


def test_render_experiment_markdown_formats_comparison_and_case_details() -> None:
    # Given dos corridas con métricas y casos desordenados
    runs = [
        RunReport(
            "dedup_heuristic_baseline",
            "run-1",
            metrics={"duplicate_decision_exact/mean": 0.875, "short_circuit_strategy/mean": 0.0},
            cases=[_case("INC-3101", "yes")],
        ),
        RunReport(
            "dedup_langgraph_agent",
            "run-2",
            metrics={
                "duplicate_decision_exact/mean": 1.0,
                "dedup_rationale_groundedness/mean": 0.75,
                "latency/p90": 3.2,
            },
            cases=[_case("INC-3101", "yes"), _case("INC-1006", "no")],
        ),
    ]

    # When se renderiza el reporte
    markdown = render_experiment_markdown("incidentops-dedup-evals", runs)

    # Then la tabla comparativa tiene una columna por corrida y solo métricas */mean
    assert "| métrica | `dedup_heuristic_baseline` | `dedup_langgraph_agent` |" in markdown
    assert "| `duplicate_decision_exact/mean` | 0.875 | 1.000 |" in markdown
    assert "| `short_circuit_strategy/mean` | 0.000 | — |" in markdown
    assert "| `dedup_rationale_groundedness/mean` | — | 0.750 |" in markdown
    assert "latency/p90" not in markdown

    # And el detalle de cada corrida va ordenado por incident_id
    agent_section = markdown[markdown.index("## Corrida `dedup_langgraph_agent`") :]
    assert agent_section.index("### INC-1006") < agent_section.index("### INC-3101")

    # And muestra salida, rationale del sistema, expectativas y Feedback (con '|' escapado)
    assert '"strategy": "langgraph_semantic"' in markdown
    assert "**Rationale del sistema:** Misma caída HTTP 502 del gateway de pagos." in markdown
    assert '"expected_agent_strategy": "langgraph_semantic_agent"' in markdown
    assert "| `duplicate_decision_exact` | no | duplicate_of coincide |" in markdown
    assert "| `dedup_rationale_groundedness` | yes | Cita el 502 real \\| sin alucinar |" in markdown


def test_render_experiment_markdown_handles_empty_experiment() -> None:
    markdown = render_experiment_markdown("incidentops-dedup-evals", [])
    assert "_No se encontraron corridas en el experimento._" in markdown
