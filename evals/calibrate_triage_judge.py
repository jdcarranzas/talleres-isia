"""Auditoría de calibración humano-vs-juez de ``triage_rationale_quality`` (Constitución VII).

Re-califica con el juez vigente (``JUDGE_RUBRIC_VERSION``) las salidas *congeladas* del agente
guardadas en ``evals/datasets/triage_judge_calibration.json``, sin volver a ejecutar el agente:
así cualquier cambio en el acuerdo se debe solo a la rúbrica o al modelo juez. Calcula la matriz
de confusión 2×2 frente al veredicto humano, el acuerdo simple y la Kappa de Cohen, y registra la
corrida ``triage_judge_calibration_<versión>`` en el experimento ``incidentops-triage-judge-calibration``.

Uso::

    docker compose --profile eval up -d mlflow
    uv run --env-file .env python -m evals.calibrate_triage_judge
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

CALIBRATION_PATH = Path(__file__).resolve().parent / "datasets" / "triage_judge_calibration.json"
EXPERIMENT_NAME = "incidentops-triage-judge-calibration"
DEFAULT_TRACKING_URI = "http://localhost:5000"
VERDICTS = ("yes", "no")


class JudgeUnavailableError(RuntimeError):
    """El juez no emitió veredicto en algún caso (cuota, red o credenciales): la calibración
    se aborta, porque una matriz sobre un subconjunto de casos sería engañosa."""


@dataclass(frozen=True)
class CalibrationReport:
    """Matriz 2×2 del juez respecto al humano (positivo = ``yes``)."""

    tp: int
    tn: int
    fp: int
    fn: int

    @property
    def total(self) -> int:
        return self.tp + self.tn + self.fp + self.fn

    @property
    def agreement(self) -> float:
        return (self.tp + self.tn) / self.total if self.total else 0.0

    @property
    def expected_agreement(self) -> float:
        """Acuerdo esperado por azar ``p_e`` con las proporciones marginales de cada anotador."""
        if not self.total:
            return 0.0
        human_yes = (self.tp + self.fn) / self.total
        judge_yes = (self.tp + self.fp) / self.total
        return human_yes * judge_yes + (1 - human_yes) * (1 - judge_yes)

    @property
    def cohen_kappa(self) -> float:
        """``κ = (p_o − p_e) / (1 − p_e)``; si ``p_e = 1`` (ambos constantes e iguales) vale 1."""
        p_e = self.expected_agreement
        if p_e >= 1.0:
            return 1.0 if self.agreement >= 1.0 else 0.0
        return (self.agreement - p_e) / (1 - p_e)

    def as_metrics(self) -> Dict[str, float]:
        return {
            "tp": self.tp,
            "tn": self.tn,
            "fp": self.fp,
            "fn": self.fn,
            "human_judge_agreement": self.agreement,
            "cohen_kappa": self.cohen_kappa,
        }


def confusion_matrix(human: Sequence[str], judge: Sequence[str]) -> CalibrationReport:
    """Cuenta TP/TN/FP/FN del juez tomando el veredicto humano como referencia."""
    if len(human) != len(judge):
        raise ValueError(f"Longitudes distintas: humano={len(human)}, juez={len(judge)}")
    counts = {"tp": 0, "tn": 0, "fp": 0, "fn": 0}
    for h, j in zip(human, judge):
        if h not in VERDICTS or j not in VERDICTS:
            raise ValueError(f"Veredicto inválido: humano={h!r}, juez={j!r}")
        key = ("t" if h == j else "f") + ("p" if j == "yes" else "n")
        counts[key] += 1
    return CalibrationReport(**counts)


def load_calibration_set(path: Path = CALIBRATION_PATH) -> List[Dict[str, Any]]:
    """Casos congelados ``{case_id, inputs, outputs, human_verdict, ...}`` validados."""
    with Path(path).open(encoding="utf-8") as handle:
        payload = json.load(handle)
    cases = payload["cases"]
    for case in cases:
        if case.get("human_verdict") not in VERDICTS:
            raise ValueError(f"{case.get('case_id')}: human_verdict debe ser 'yes' o 'no'.")
        if not isinstance(case.get("outputs"), dict) or "rationale" not in case["outputs"]:
            raise ValueError(f"{case.get('case_id')}: outputs debe incluir 'rationale'.")
    return cases


def _verdicts_by_incident(result_df: Any, judge_name: str) -> Dict[str, str]:
    verdicts: Dict[str, str] = {}
    for _, row in result_df.iterrows():
        request = row["request"]
        if isinstance(request, str):
            request = json.loads(request)
        verdicts[request["incident_id"]] = str(row[f"{judge_name}/value"]).strip().lower()
    return verdicts


def run(
    judge_model: Optional[str] = None,
    tracking_uri: Optional[str] = None,
    judge: Any = None,
    rubric_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Re-califica el set congelado con el juez y registra la calibración en MLflow."""
    import mlflow

    from evals.scorers.triage_scorers import (
        DEFAULT_JUDGE_MODEL,
        JUDGE_RUBRIC_VERSION,
        build_triage_rationale_judge,
    )

    cases = load_calibration_set()
    rubric = rubric_version or JUDGE_RUBRIC_VERSION
    judge = judge or build_triage_rationale_judge(judge_model, rubric_version=rubric)
    model_name = (judge_model or os.environ.get("GEMINI_JUDGE_MODEL") or DEFAULT_JUDGE_MODEL).strip()

    mlflow.set_tracking_uri(tracking_uri or os.environ.get("MLFLOW_TRACKING_URI") or DEFAULT_TRACKING_URI)
    mlflow.set_experiment(EXPERIMENT_NAME)
    data = [{"inputs": case["inputs"], "outputs": case["outputs"]} for case in cases]
    with mlflow.start_run(run_name=f"triage_judge_calibration_{rubric}"):
        mlflow.log_params(
            {
                "judge_model": model_name,
                "judge_rubric_version": rubric,
                "calibration_set": CALIBRATION_PATH.name,
                "n_cases": len(cases),
            }
        )
        result = mlflow.genai.evaluate(data=data, scorers=[judge])
        verdicts = _verdicts_by_incident(result.result_df, judge.name)
        judge_verdicts = [verdicts.get(case["inputs"]["incident_id"], "") for case in cases]
        failed = [case["case_id"] for case, v in zip(cases, judge_verdicts) if v not in VERDICTS]
        mlflow.log_metric("judge_errors", len(failed))
        if failed:
            raise JudgeUnavailableError(
                f"El juez no emitió veredicto en {len(failed)}/{len(cases)} casos ({', '.join(failed)}); "
                "revise los errores en las trazas (cuota, red o credenciales) y repita la calibración."
            )
        report = confusion_matrix([case["human_verdict"] for case in cases], judge_verdicts)
        mlflow.log_metrics(report.as_metrics())

    _print_report(cases, judge_verdicts, report, rubric, model_name)
    return {"report": report, "judge_verdicts": dict(zip((c["case_id"] for c in cases), judge_verdicts))}


def _print_report(
    cases: Sequence[Mapping[str, Any]],
    judge_verdicts: Sequence[str],
    report: CalibrationReport,
    rubric: str,
    model_name: str,
) -> None:
    print(f"\n=== Calibración humano-vs-juez (rúbrica {rubric}, gemini:/{model_name}) ===")
    print(f"{'caso':<10} {'humano':>6} {'juez':>5}  acuerdo")
    for case, verdict in zip(cases, judge_verdicts):
        human = case["human_verdict"]
        tag = "✓" if human == verdict else ("FP" if verdict == "yes" else "FN")
        print(f"{case['case_id']:<10} {human:>6} {verdict:>5}  {tag}")
    print(
        f"TP={report.tp} TN={report.tn} FP={report.fp} FN={report.fn} | "
        f"acuerdo={report.agreement:.0%} | p_e={report.expected_agreement:.2f} | "
        f"kappa={report.cohen_kappa:.2f}"
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--judge-model", default=None, help="Por defecto GEMINI_JUDGE_MODEL.")
    parser.add_argument(
        "--rubric",
        default=None,
        choices=["v1", "v2"],
        help="Rúbrica a calibrar (por defecto la vigente, JUDGE_RUBRIC_VERSION).",
    )
    args = parser.parse_args(argv)
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key or api_key.startswith("reemplaza_"):
        print("GEMINI_API_KEY no está configurada (juez LLM).", file=sys.stderr)
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        run(judge_model=args.judge_model, rubric_version=args.rubric)
    except JudgeUnavailableError as exc:
        print(f"Calibración incompleta: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
