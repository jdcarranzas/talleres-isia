"""Inspección de evaluaciones MLflow 3 desde consola o Markdown (sin abrir la UI en :5000).

Selecciona la corrida más reciente de cada ``run_name`` del experimento, imprime la tabla
comparativa de métricas ``*/mean`` y el detalle caso por caso (ordenado por ``incident_id``):
salida estructurada, ``rationale`` del sistema, expectativas y cada ``Feedback`` (scorers y juez).

Uso::

    uv run --env-file .env python -m evals.inspect_eval
    uv run --env-file .env python -m evals.inspect_eval --run-name dedup_langgraph_agent
    uv run --env-file .env python -m evals.inspect_eval --output evals/reports/dedup_report.md
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

DEFAULT_EXPERIMENT = "incidentops-dedup-evals"
DEFAULT_TRACKING_URI = "http://localhost:5000"
_METRIC_PREFIX = "metrics."
_MEAN_SUFFIX = "/mean"


# --- Modelo intermedio (independiente de MLflow: probado offline) ----------------
@dataclass(frozen=True)
class FeedbackDetail:
    name: str
    value: Any
    rationale: str = ""
    source: str = ""


@dataclass
class CaseDetail:
    inputs: Dict[str, Any]
    outputs: Dict[str, Any]
    expectations: Dict[str, Any] = field(default_factory=dict)
    feedbacks: List[FeedbackDetail] = field(default_factory=list)
    trace_id: str = ""

    @property
    def incident_id(self) -> str:
        return str(self.inputs.get("incident_id", ""))


@dataclass
class RunReport:
    run_name: str
    run_id: str
    start_time: Optional[datetime] = None
    metrics: Dict[str, float] = field(default_factory=dict)
    cases: List[CaseDetail] = field(default_factory=list)


# --- Render puro ---------------------------------------------------------------
def _cell(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return " ".join(str(text).split()).replace("|", "\\|")


def _format_metric(value: Optional[float]) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "—"
    return f"{value:.3f}"


def _json_block(payload: Any) -> List[str]:
    return ["```json", json.dumps(payload, ensure_ascii=False, indent=2, default=str), "```"]


def render_experiment_markdown(
    experiment_name: str,
    runs: Sequence[RunReport],
    tracking_uri: str = "",
) -> str:
    """Reporte Markdown: tabla comparativa de ``*/mean`` + detalle por corrida y caso."""
    lines: List[str] = [f"# Reporte de evaluación · `{experiment_name}`", ""]
    if tracking_uri:
        lines += [f"- Tracking URI: `{tracking_uri}`"]
    lines += [f"- Corridas: {len(runs)} (la más reciente de cada `run_name`)", ""]

    if not runs:
        lines += ["_No se encontraron corridas en el experimento._", ""]
        return "\n".join(lines)

    lines += ["## Métricas comparativas (`*/mean`)", ""]
    metric_names = sorted({name for run in runs for name in run.metrics if name.endswith(_MEAN_SUFFIX)})
    lines.append("| métrica | " + " | ".join(f"`{run.run_name}`" for run in runs) + " |")
    lines.append("|---|" + "---:|" * len(runs))
    for name in metric_names:
        cells = [_format_metric(run.metrics.get(name)) for run in runs]
        lines.append(f"| `{name}` | " + " | ".join(cells) + " |")
    if not metric_names:
        lines.append("| _(sin métricas */mean)_ |" + " — |" * len(runs))
    lines.append("")

    for run in runs:
        started = run.start_time.strftime("%Y-%m-%d %H:%M:%S %Z") if run.start_time else "—"
        lines += [
            f"## Corrida `{run.run_name}`",
            "",
            f"- run_id: `{run.run_id}` · inicio: {started} · casos: {len(run.cases)}",
            "",
        ]
        if not run.cases:
            lines += ["_Sin trazas asociadas a la corrida._", ""]
            continue
        for case in sorted(run.cases, key=lambda c: c.incident_id):
            outputs = case.outputs or {}
            lines += [f"### {case.incident_id or '(sin incident_id)'}", ""]
            if case.inputs.get("title"):
                lines += [f"**Título:** {_cell(case.inputs['title'])}", ""]
            structured = {k: v for k, v in outputs.items() if k != "rationale"}
            lines += ["**Salida estructurada**", "", *_json_block(structured), ""]
            lines += [f"**Rationale del sistema:** {_cell(outputs.get('rationale', '—')) or '—'}", ""]
            lines += ["**Expectativas**", "", *_json_block(case.expectations), ""]
            lines += ["**Feedback**", "", "| scorer | valor | rationale |", "|---|---|---|"]
            for feedback in sorted(case.feedbacks, key=lambda f: f.name):
                lines.append(
                    f"| `{feedback.name}` | {_cell(feedback.value)} | {_cell(feedback.rationale) or '—'} |"
                )
            if not case.feedbacks:
                lines.append("| — | — | — |")
            lines.append("")
    return "\n".join(lines)


# --- Extracción desde MLflow ---------------------------------------------------
def _parse_json(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {"value": raw}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def trace_to_case(trace: Any) -> CaseDetail:
    """Convierte un ``mlflow.entities.Trace`` de ``mlflow.genai.evaluate`` en ``CaseDetail``."""
    from mlflow.entities import Expectation, Feedback

    expectations: Dict[str, Any] = {}
    feedbacks: List[FeedbackDetail] = []
    for assessment in trace.info.assessments or []:
        if isinstance(assessment, Expectation):
            expectations[assessment.name] = assessment.value
        elif isinstance(assessment, Feedback):
            value = assessment.value
            rationale = assessment.rationale or ""
            if value is None and assessment.error is not None:
                value = "error"
                rationale = rationale or str(getattr(assessment.error, "error_message", assessment.error))
            source = getattr(assessment.source, "source_type", "") if assessment.source else ""
            feedbacks.append(FeedbackDetail(assessment.name, value, rationale, str(source)))
    return CaseDetail(
        inputs=_parse_json(trace.data.request),
        outputs=_parse_json(trace.data.response),
        expectations=expectations,
        feedbacks=feedbacks,
        trace_id=trace.info.trace_id,
    )


def collect_run_reports(experiment_name: str, run_name: Optional[str] = None) -> List[RunReport]:
    """Corrida más reciente por ``run_name`` (opcionalmente solo una) con sus trazas y métricas."""
    import mlflow

    experiment = mlflow.get_experiment_by_name(experiment_name)
    if experiment is None:
        raise LookupError(f"No existe el experimento '{experiment_name}' en {mlflow.get_tracking_uri()}.")

    filter_string = f"tags.mlflow.runName = '{run_name}'" if run_name else ""
    runs_df = mlflow.search_runs(
        experiment_ids=[experiment.experiment_id],
        filter_string=filter_string,
        order_by=["attributes.start_time DESC"],
    )

    reports: List[RunReport] = []
    seen: set = set()
    for _, row in runs_df.iterrows():
        name = row.get("tags.mlflow.runName") or row["run_id"]
        if name in seen:
            continue
        seen.add(name)
        metrics = {
            column[len(_METRIC_PREFIX) :]: float(value)
            for column, value in row.items()
            if column.startswith(_METRIC_PREFIX) and value is not None and not _is_nan(value)
        }
        traces = mlflow.search_traces(
            locations=[experiment.experiment_id], run_id=row["run_id"], return_type="list"
        )
        start = row.get("start_time")
        reports.append(
            RunReport(
                run_name=name,
                run_id=row["run_id"],
                start_time=start.to_pydatetime() if hasattr(start, "to_pydatetime") else start,
                metrics=metrics,
                cases=[trace_to_case(trace) for trace in traces if trace.info.assessments],
            )
        )
    reports.sort(key=lambda r: r.run_name)
    return reports


def _is_nan(value: Any) -> bool:
    return isinstance(value, float) and math.isnan(value)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Inspecciona corridas de mlflow.genai.evaluate.")
    parser.add_argument("--experiment", default=DEFAULT_EXPERIMENT)
    parser.add_argument("--run-name", default=None, help="Filtra una sola corrida por run_name.")
    parser.add_argument(
        "--tracking-uri",
        default=os.environ.get("MLFLOW_TRACKING_URI") or DEFAULT_TRACKING_URI,
        help="Por defecto MLFLOW_TRACKING_URI o http://localhost:5000.",
    )
    parser.add_argument("--output", type=Path, default=None, help="Ruta para exportar el reporte Markdown.")
    args = parser.parse_args(argv)

    import mlflow

    mlflow.set_tracking_uri(args.tracking_uri)
    try:
        reports = collect_run_reports(args.experiment, args.run_name)
    except LookupError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    markdown = render_experiment_markdown(args.experiment, reports, tracking_uri=args.tracking_uri)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(markdown)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(markdown + "\n", encoding="utf-8")
        generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        print(f"\nReporte exportado a {args.output} ({generated}).", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
