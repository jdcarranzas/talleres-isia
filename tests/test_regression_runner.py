"""``just regression`` (IO-05): sin LLM, con umbrales fijos y sin dejar contenedores."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

from evals import run_regression

PASSING = [{"name": name, "value": minimum} for name, minimum in run_regression.THRESHOLDS.items()]


@pytest.fixture
def runner(monkeypatch, tmp_path):
    """Runner con Docker y MLflow sustituidos; registra el entorno que ven las evals."""
    seen: dict = {}
    environ = {
        "PATH": "x",
        "GEMINI_API_KEY": "secreta",
        "GEMINI_MODEL": "m",
        "GEMINI_JUDGE_MODEL": "j",
        "GOOGLE_API_KEY": "g",
        "MLFLOW_TRACKING_URI": "http://remoto",
        "DATABASE_URL": "postgresql://operativa",
        "EVAL_DATABASE_URL": "postgresql://eval",
    }
    monkeypatch.setattr(run_regression.os, "environ", environ)
    monkeypatch.setattr(run_regression, "METRICS_PATH", tmp_path / "metrics.extra.json")
    monkeypatch.setattr(run_regression, "run_postgres_tests", lambda: True)
    monkeypatch.setattr(run_regression, "run_evals", lambda: seen.update(environ) or PASSING)
    return SimpleNamespace(seen=seen, metrics=tmp_path / "metrics.extra.json")


def test_recipe_runs_without_llm_or_remote_configuration(runner) -> None:
    # Given un entorno con credenciales de Gemini, un MLflow remoto y bases configuradas
    # When corre la regresión
    assert run_regression.main() == 0
    # Then las evals no ven ninguna de esas variables
    visible = {name for name in runner.seen if not name.startswith("PYTEST_")}
    assert visible == {"PATH", "MLFLOW_DISABLE_TELEMETRY"}


def test_metric_below_threshold_fails_but_is_still_reported(runner, monkeypatch) -> None:
    worse = [{**metric, "value": metric["value"] - 0.1} for metric in PASSING[:1]] + PASSING[1:]
    monkeypatch.setattr(run_regression, "run_evals", lambda: worse)
    assert run_regression.main() == 1
    assert json.loads(runner.metrics.read_text(encoding="utf-8"))["evals"][0] == worse[0]


def test_missing_metric_counts_as_regression() -> None:
    assert len(run_regression.below_threshold(PASSING[1:])) == 1


def test_database_failure_fails_the_recipe(runner, monkeypatch) -> None:
    monkeypatch.setattr(run_regression, "run_postgres_tests", lambda: False)
    assert run_regression.main() == 1


@pytest.mark.parametrize("failing_step", ["up", "pytest"])
def test_database_is_always_removed(monkeypatch, failing_step) -> None:
    calls = []

    def fake_run(command, check=False, **_):
        calls.append(command)
        if failing_step in command:
            if check:
                raise subprocess.CalledProcessError(1, command)
            return SimpleNamespace(returncode=1)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(run_regression.subprocess, "run", fake_run)
    if failing_step == "up":
        with pytest.raises(subprocess.CalledProcessError):
            run_regression.run_postgres_tests()
    else:
        assert run_regression.run_postgres_tests() is False
    assert calls[-1][-2:] == ["down", "-v"]


def test_judge_calibration_comes_from_the_versioned_log(tmp_path) -> None:
    metric = run_regression.judge_calibration()
    assert metric is not None
    assert metric["value"] == pytest.approx(0.21, abs=0.005)
    assert "manual run" in metric["dataset"]
    assert run_regression.judge_calibration(tmp_path / "no-existe.md") is None


def test_graph_is_generated_from_the_compiled_agents() -> None:
    graph = run_regression.agent_graph()
    ids = {node["id"] for node in graph["nodes"]}
    assert {node["id"] for node in graph["nodes"] if node.get("main")} == {
        "triage.__start__",
        "triage.retrieve_similar_incidents",
        "triage.reason_triage",
        "triage.fallback_rule_based",
        "triage.__end__",
    }
    assert "dedup.verify_duplicates" in ids
    assert {end for edge in graph["edges"] for end in (edge["from"], edge["to"])} == ids
    assert {
        "from": "triage.reason_triage",
        "to": "triage.fallback_rule_based",
        "label": "conditional",
    } in graph["edges"]
