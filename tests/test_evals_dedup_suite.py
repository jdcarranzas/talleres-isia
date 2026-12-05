"""Aceptación BDD (offline) del golden dataset y scorers de duplicados (evals/)."""

from __future__ import annotations

import inspect
from collections import Counter

import pytest

from evals.run_dedup_eval import INPUT_KEYS, load_dedup_dataset, make_predict_fn
from evals.scorers.dedup_scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.seed_corpus import RESERVED_DUPLICATE_QUERY_IDS, seed_eval_corpus
from src.adapters.outbound.langgraph_duplicate_detector import HeuristicDuplicateDetector
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository


def test_golden_dataset_is_balanced_with_exact_input_keys() -> None:
    # Given el golden dataset / Then 8 casos, 2 por categoría y exactamente 4 llaves de inputs
    records = load_dedup_dataset()
    assert len(records) == 8
    assert all(set(r["inputs"]) == set(INPUT_KEYS) for r in records)
    ids = [r["inputs"]["incident_id"] for r in records]
    assert set(RESERVED_DUPLICATE_QUERY_IDS) <= set(ids)
    import json

    from evals.run_dedup_eval import DATASET_PATH

    categories = Counter(c["category"] for c in json.loads(DATASET_PATH.read_text(encoding="utf-8")))
    assert set(categories.values()) == {2} and len(categories) == 4


def test_predict_fn_receives_exactly_the_four_inputs() -> None:
    predict_fn = make_predict_fn(HeuristicDuplicateDetector(SQLiteIncidentRepository(":memory:")))
    assert tuple(inspect.signature(predict_fn).parameters) == INPUT_KEYS


@pytest.mark.parametrize(
    ("outputs", "expected"),
    [
        ({"is_duplicate": True, "duplicate_of": ["INC-1001"]}, "yes"),
        ({"is_duplicate": True, "duplicate_of": ["INC-1001", "INC-1003"]}, "no"),
        ({"is_duplicate": False, "duplicate_of": []}, "no"),
    ],
)
def test_duplicate_decision_exact(outputs: dict, expected: str) -> None:
    expectations = {"is_duplicate": True, "duplicate_of": ["INC-1001"]}
    feedback = duplicate_decision_exact(outputs=outputs, expectations=expectations)
    assert feedback.value == expected
    assert feedback.rationale


@pytest.mark.parametrize(
    ("strategy", "expected_label", "expected"),
    [
        ("langgraph_semantic", "langgraph_semantic_agent", "yes"),
        ("langgraph_semantic_agent", "langgraph_semantic_agent", "yes"),
        ("semantic_short_circuit", "langgraph_semantic_agent", "no"),
        ("semantic_short_circuit", "semantic_short_circuit", "yes"),
        ("langgraph_semantic", "semantic_short_circuit", "no"),
        ("heuristic_fallback", "semantic_short_circuit", "no"),
        ("heuristic", "langgraph_semantic_agent", "no"),
    ],
)
def test_short_circuit_strategy(strategy: str, expected_label: str, expected: str) -> None:
    feedback = short_circuit_strategy(
        outputs={"strategy": strategy}, expectations={"expected_agent_strategy": expected_label}
    )
    assert feedback.value == expected


def test_heuristic_baseline_misses_only_the_paraphrase_without_shared_key() -> None:
    # Given el corpus canónico sembrado en memoria y el baseline heurístico
    repository = SQLiteIncidentRepository(":memory:")
    seed_eval_corpus(repository)
    predict_fn = make_predict_fn(HeuristicDuplicateDetector(repository))
    # When se evalúa cada caso del golden dataset
    failed = [
        r["inputs"]["incident_id"]
        for r in load_dedup_dataset()
        if duplicate_decision_exact(outputs=predict_fn(**r["inputs"]), expectations=r["expectations"]).value
        != "yes"
    ]
    # Then solo falla la paráfrasis INC-3202 (clave léxica distinta a la de INC-1001)
    assert failed == ["INC-3202"]


def test_rationale_judge_builds_with_reserved_variables_only() -> None:
    judge = build_dedup_rationale_judge("gemini-2.5-flash")
    assert judge.name == "dedup_rationale_groundedness"
