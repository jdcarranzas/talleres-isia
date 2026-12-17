"""Aceptación BDD (offline) del reporte Markdown de evaluaciones (evals/inspect_eval.py)."""

from __future__ import annotations

from evals.inspect_eval import CaseDetail, FeedbackDetail, RunReport, render_experiment_markdown


def _case(incident_id: str, decision: str) -> CaseDetail:
    return CaseDetail(
        inputs={
            "incident_id": incident_id,
            "title": f"Título {incident_id}",
            "raw_text": "...",
            "duplicate_group_key": "k",
        },
        outputs={
            "is_duplicate": True,
            "duplicate_of": ["INC-1001"],
            "strategy": "langgraph_semantic",
            "rationale": "Misma caída 502 | pasarela de pagos",
            "candidate_ids": ["INC-1001"],
        },
        expectations={"is_duplicate": True, "duplicate_of": ["INC-1001"]},
        feedbacks=[
            FeedbackDetail("short_circuit_strategy", "yes", "coincide"),
            FeedbackDetail("duplicate_decision_exact", decision, "detalle"),
        ],
    )


def test_render_compares_mean_metrics_and_orders_cases_by_incident_id() -> None:
    # Given dos corridas con métricas */mean y casos desordenados
    runs = [
        RunReport(
            "dedup_heuristic_baseline",
            "r1",
            metrics={"duplicate_decision_exact/mean": 0.875, "other/max": 1.0},
        ),
        RunReport(
            "dedup_langgraph_agent",
            "r2",
            metrics={"duplicate_decision_exact/mean": 1.0, "short_circuit_strategy/mean": 0.75},
            cases=[_case("INC-3101", "yes"), _case("INC-1006", "no")],
        ),
    ]

    # When se renderiza el reporte
    markdown = render_experiment_markdown("incidentops-dedup-evals", runs)

    # Then la tabla compara solo */mean, con "—" donde falta la métrica
    assert "| `duplicate_decision_exact/mean` | 0.875 | 1.000 |" in markdown
    assert "| `short_circuit_strategy/mean` | — | 0.750 |" in markdown
    assert "other/max" not in markdown
    # And el detalle aparece ordenado por incident_id, con rationale y feedback escapados
    assert markdown.index("### INC-1006") < markdown.index("### INC-3101")
    assert "Misma caída 502 \\| pasarela de pagos" in markdown
    assert "| `duplicate_decision_exact` | no | detalle |" in markdown
    assert "_Sin trazas asociadas a la corrida._" in markdown  # baseline sin casos


def test_render_handles_empty_experiment() -> None:
    markdown = render_experiment_markdown("vacío", [])
    assert "_No se encontraron corridas en el experimento._" in markdown
