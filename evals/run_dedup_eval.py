"""Suite de evaluación MLflow 3: ``HeuristicDuplicateDetector`` vs ``LangGraphDuplicateDetector``.

Prepara ``db-eval`` (siembra los 8 incidentes canónicos con pgvector), ejecuta dos corridas
nombradas en el experimento ``incidentops-dedup-evals`` sobre ``evals/datasets/dedup_golden.json``
y muestra un resumen comparativo de métricas. La BD operativa ``db`` nunca se toca.

Uso::

    docker compose --profile eval up -d
    uv run --env-file .env python -m evals.run_dedup_eval              # con juez LLM
    uv run --env-file .env python -m evals.run_dedup_eval --skip-judge # solo deterministas
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import mlflow
from mlflow.entities import SpanType

from evals.scorers.dedup_scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.seed_corpus import (
    CANONICAL_INCIDENT_IDS,
    EvalEnvironmentError,
    prepare_eval_environment,
    resolve_eval_database_url,
)
from src.application.ports import DuplicateDetectorPort

DATASET_PATH = Path(__file__).resolve().parent / "datasets" / "dedup_golden.json"
EXPERIMENT_NAME = "incidentops-dedup-evals"
DEFAULT_TRACKING_URI = "http://localhost:5000"
INPUT_KEYS = ("incident_id", "title", "raw_text", "duplicate_group_key")

PredictFn = Callable[[str, str, str, str], Dict[str, Any]]


def load_dedup_dataset(path: Path = DATASET_PATH) -> List[Dict[str, Dict[str, Any]]]:
    """Devuelve ``[{"inputs": ..., "expectations": ...}, ...]`` validando las 4 llaves de inputs."""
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


def make_predict_fn(detector: DuplicateDetectorPort) -> PredictFn:
    """Envuelve un detector en el ``predict_fn`` que ``mlflow.genai.evaluate`` invoca con ``**inputs``.

    Se trazea explícitamente para que la traza de cada caso sea ``predict_fn`` y no la llamada
    cruda del SDK ``google-genai`` capturada por el autologging (ver ``run_triage_eval``).
    """

    @mlflow.trace(name="predict_fn", span_type=SpanType.AGENT)
    def predict_fn(incident_id: str, title: str, raw_text: str, duplicate_group_key: str) -> Dict[str, Any]:
        result = detector.detect_open_duplicates(
            incident_id=incident_id,
            title=title,
            raw_text=raw_text,
            duplicate_group_key=duplicate_group_key,
        )
        return asdict(result)

    return predict_fn


def _build_detectors(eval_dsn: str) -> Dict[str, DuplicateDetectorPort]:
    from src.adapters.outbound.factory import create_repository
    from src.adapters.outbound.langgraph_duplicate_detector import (
        HeuristicDuplicateDetector,
        LangGraphDuplicateDetector,
    )
    from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore

    repository = create_repository(eval_dsn)
    semantic_store = PgVectorIncidentSemanticStore(dsn=eval_dsn)
    return {
        "dedup_heuristic_baseline": HeuristicDuplicateDetector(repository),
        "dedup_langgraph_agent": LangGraphDuplicateDetector(semantic_store, repository),
    }


def _run_params(run_name: str, detector: DuplicateDetectorPort, skip_judge: bool) -> Dict[str, Any]:
    from src.adapters.outbound.langgraph_duplicate_detector import (
        CANDIDATE_LIMIT,
        SEMANTIC_MIN_SIMILARITY,
    )

    params: Dict[str, Any] = {
        "detector": type(detector).__name__,
        "dataset": DATASET_PATH.name,
        "seeded_corpus": ",".join(CANONICAL_INCIDENT_IDS),
        "eval_database": "db-eval:5433/incidentops_eval",
        "judge_enabled": not skip_judge,
    }
    if run_name == "dedup_langgraph_agent":
        params.update(
            chat_model=getattr(detector, "_chat_model", ""),
            embedding_model=os.environ.get("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001"),
            candidate_limit=CANDIDATE_LIMIT,
            semantic_min_similarity=SEMANTIC_MIN_SIMILARITY,
        )
    if not skip_judge:
        params["judge_model"] = os.environ.get("GEMINI_JUDGE_MODEL") or "gemini-2.5-flash"
    return params


def _print_summary(metrics_by_run: Dict[str, Dict[str, float]]) -> None:
    runs = list(metrics_by_run)
    keys = sorted({key for metrics in metrics_by_run.values() for key in metrics})
    width = max([len(k) for k in keys] + [10])
    print("\n=== Resumen comparativo (incidentops-dedup-evals) ===")
    print(f"{'métrica'.ljust(width)}  " + "  ".join(run.rjust(26) for run in runs))
    for key in keys:
        cells = []
        for run in runs:
            value = metrics_by_run[run].get(key)
            cells.append(("—" if value is None else f"{value:.3f}").rjust(26))
        print(f"{key.ljust(width)}  " + "  ".join(cells))


def run(skip_judge: bool = False) -> Dict[str, Dict[str, float]]:
    eval_dsn = resolve_eval_database_url()
    seeded = prepare_eval_environment()
    print(f"db-eval preparado: {len(seeded)} incidentes canónicos sembrados ({', '.join(seeded)})")

    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI") or DEFAULT_TRACKING_URI)
    mlflow.set_experiment(EXPERIMENT_NAME)

    dataset = load_dedup_dataset()
    scorers: List[Any] = [duplicate_decision_exact, short_circuit_strategy]
    if not skip_judge:
        scorers.append(build_dedup_rationale_judge())

    metrics_by_run: Dict[str, Dict[str, float]] = {}
    for run_name, detector in _build_detectors(eval_dsn).items():
        with mlflow.start_run(run_name=run_name):
            mlflow.log_params(_run_params(run_name, detector, skip_judge))
            result = mlflow.genai.evaluate(
                data=dataset,
                predict_fn=make_predict_fn(detector),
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
        help="Omite el juez LLM dedup_rationale_groundedness (solo scorers deterministas).",
    )
    args = parser.parse_args(argv)

    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key or api_key.startswith("reemplaza_"):
        print("GEMINI_API_KEY no está configurada (embeddings, agente y juez).", file=sys.stderr)
        return 2
    try:
        run(skip_judge=args.skip_judge)
    except EvalEnvironmentError as exc:
        print(f"Entorno de evaluación inválido: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
