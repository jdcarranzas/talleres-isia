"""Suite de evaluación MLflow 3: ``RuleBasedTriageClassifier`` vs ``LangGraphTriageAgent`` (Hito 006).

Prepara ``db-eval`` (siembra los 8 incidentes canónicos con pgvector), ejecuta dos corridas
nombradas en el experimento ``incidentops-triage-evals`` sobre ``evals/datasets/triage_golden.json``
y muestra un resumen comparativo de métricas. La BD operativa ``db`` y ``src/`` nunca se tocan.

Uso::

    docker compose --profile eval up -d
    uv run --env-file .env python -m evals.run_triage_eval              # con juez LLM
    uv run --env-file .env python -m evals.run_triage_eval --skip-judge # solo deterministas
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

import mlflow
from mlflow.entities import SpanType

from evals.scorers.triage_scorers import (
    DEFAULT_JUDGE_MODEL,
    JUDGE_RUBRIC_VERSION,
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)
from evals.seed_corpus import (
    CANONICAL_INCIDENT_IDS,
    EvalEnvironmentError,
    prepare_eval_environment,
    resolve_eval_database_url,
)
from src.application.ports import TriageClassifierPort
from src.domain.models import TriageResult

DATASET_PATH = Path(__file__).resolve().parent / "datasets" / "triage_golden.json"
EXPERIMENT_NAME = "incidentops-triage-evals"
DEFAULT_TRACKING_URI = "http://localhost:5000"
INPUT_KEYS = ("incident_id", "raw_text")
BASELINE_RUN = "triage_rules_baseline"
AGENT_RUN = "triage_langgraph_agent"
BASELINE_STRATEGY = "heuristic_baseline"

PredictFn = Callable[[str, str], Dict[str, Any]]


def load_triage_dataset(path: Path = DATASET_PATH) -> List[Dict[str, Dict[str, Any]]]:
    """Devuelve ``[{"inputs": ..., "expectations": ...}, ...]`` validando las llaves de ``inputs``."""
    with Path(path).open(encoding="utf-8") as handle:
        cases = json.load(handle)
    records = []
    for case in cases:
        inputs = case["inputs"]
        if set(inputs) != set(INPUT_KEYS):
            raise ValueError(
                f"{case.get('case_id')}: inputs debe tener exactamente {INPUT_KEYS}; "
                f"recibido {sorted(inputs)}"
            )
        records.append({"inputs": dict(inputs), "expectations": dict(case["expectations"])})
    return records


def triage_result_to_outputs(result: TriageResult) -> Dict[str, Any]:
    """Proyección JSON-serializable de ``TriageResult`` que reciben scorers y juez."""
    return {
        "incident_id": result.incident_id,
        "severity": result.severity,
        "component": result.component,
        "recommended_team": result.recommended_team,
        "symptom_category": result.symptom_category,
        "impact_scope": result.impact_scope,
        "rationale": result.rationale,
        "strategy": result.strategy,
        "similar_incident_ids": list(result.similar_incident_ids),
        "duplicate_group_key": result.duplicate_group_key,
    }


def make_predict_fn(classifier: TriageClassifierPort) -> PredictFn:
    """Envuelve un clasificador en el ``predict_fn`` que ``mlflow.genai.evaluate`` invoca con ``**inputs``.

    Se trazea explícitamente: si no, ``evaluate`` detecta las trazas del autologging de
    ``google-genai`` (llamada al LLM, embeddings) como si ``predict_fn`` ya estuviera trazeado y
    asocia a cada caso la llamada cruda del SDK en lugar de la entrada/salida del clasificador.
    """

    @mlflow.trace(name="predict_fn", span_type=SpanType.AGENT)
    def predict_fn(incident_id: str, raw_text: str) -> Dict[str, Any]:
        return triage_result_to_outputs(classifier.classify(incident_id, raw_text))

    return predict_fn


def _build_classifiers(eval_dsn: str) -> Dict[str, TriageClassifierPort]:
    """Baseline determinista y agente LangGraph conectado a pgvector sobre ``db-eval``."""
    from src.adapters.outbound.factory import create_repository
    from src.adapters.outbound.langgraph_triage_agent import LangGraphTriageAgent
    from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore
    from src.domain.triage_rules import RuleBasedTriageClassifier

    repository = create_repository(eval_dsn)
    semantic_store = PgVectorIncidentSemanticStore(dsn=eval_dsn)
    return {
        BASELINE_RUN: RuleBasedTriageClassifier(strategy=BASELINE_STRATEGY),
        AGENT_RUN: LangGraphTriageAgent(semantic_store=semantic_store, repository=repository),
    }


def _run_params(run_name: str, classifier: TriageClassifierPort, skip_judge: bool) -> Dict[str, Any]:
    params: Dict[str, Any] = {
        "classifier": type(classifier).__name__,
        "strategy_label": getattr(classifier, "strategy", "langgraph_agent"),
        "dataset": DATASET_PATH.name,
        "seeded_corpus": ",".join(CANONICAL_INCIDENT_IDS),
        "eval_database": "db-eval:5433/incidentops_eval",
        "judge_enabled": not skip_judge,
    }
    if run_name == AGENT_RUN:
        from src.adapters.outbound.langgraph_triage_agent import SIMILAR_LIMIT, SIMILAR_MIN_SIMILARITY

        params.update(
            chat_model=getattr(classifier, "_chat_model", ""),
            embedding_model=os.environ.get("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001"),
            similar_limit=SIMILAR_LIMIT,
            similar_min_similarity=SIMILAR_MIN_SIMILARITY,
        )
    if not skip_judge:
        params["judge_model"] = os.environ.get("GEMINI_JUDGE_MODEL") or DEFAULT_JUDGE_MODEL
        params["judge_rubric_version"] = JUDGE_RUBRIC_VERSION
    return params


def _print_summary(metrics_by_run: Mapping[str, Mapping[str, float]]) -> None:
    runs = list(metrics_by_run)
    keys = sorted({key for metrics in metrics_by_run.values() for key in metrics if key.endswith("/mean")})
    width = max([len(k) for k in keys] + [10])
    print(f"\n=== Resumen comparativo ({EXPERIMENT_NAME}) ===")
    print(f"{'métrica'.ljust(width)}  " + "  ".join(run.rjust(24) for run in runs))
    for key in keys:
        cells = []
        for run in runs:
            value = metrics_by_run[run].get(key)
            cells.append(("—" if value is None else f"{value:.3f}").rjust(24))
        print(f"{key.ljust(width)}  " + "  ".join(cells))


def run(
    skip_judge: bool = False,
    tracking_uri: Optional[str] = None,
    classifiers: Optional[Mapping[str, TriageClassifierPort]] = None,
    prepare_environment: Callable[[], List[str]] = prepare_eval_environment,
) -> Dict[str, Dict[str, float]]:
    """Prepara ``db-eval``, ejecuta las dos corridas nombradas y devuelve sus métricas.

    ``classifiers``, ``prepare_environment`` y ``tracking_uri`` son inyectables para las
    pruebas offline; en uso real se componen sobre ``EVAL_DATABASE_URL`` y ``MLFLOW_TRACKING_URI``.
    """
    seeded = prepare_environment()
    print(f"db-eval preparado: {len(seeded)} incidentes canónicos sembrados ({', '.join(seeded)})")

    mlflow.set_tracking_uri(tracking_uri or os.environ.get("MLFLOW_TRACKING_URI") or DEFAULT_TRACKING_URI)
    mlflow.set_experiment(EXPERIMENT_NAME)

    if classifiers is None:
        classifiers = _build_classifiers(resolve_eval_database_url())

    dataset = load_triage_dataset()
    scorers: List[Any] = [severity_exact_match, team_exact_match, domain_contract_and_strategy]
    if not skip_judge:
        scorers.append(build_triage_rationale_judge())

    metrics_by_run: Dict[str, Dict[str, float]] = {}
    for run_name, classifier in classifiers.items():
        with mlflow.start_run(run_name=run_name):
            mlflow.log_params(_run_params(run_name, classifier, skip_judge))
            result = mlflow.genai.evaluate(
                data=dataset,
                predict_fn=make_predict_fn(classifier),
                scorers=scorers,
            )
        metrics_by_run[run_name] = {
            key: float(value)
            for key, value in (result.metrics or {}).items()
            if isinstance(value, (int, float))
        }
    _print_summary(metrics_by_run)
    return metrics_by_run


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--skip-judge",
        action="store_true",
        help="Omite el juez LLM triage_rationale_quality (solo scorers deterministas).",
    )
    args = parser.parse_args(argv)

    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key or api_key.startswith("reemplaza_"):
        print("GEMINI_API_KEY no está configurada (embeddings, agente y juez).", file=sys.stderr)
        return 2
    try:
        resolve_eval_database_url()
        run(skip_judge=args.skip_judge)
    except EvalEnvironmentError as exc:
        print(f"Entorno de evaluación inválido: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
