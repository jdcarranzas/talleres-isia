"""Trazabilidad opt-in con MLflow: apagada es no-op; encendida traza el grafo (100 % offline)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import mlflow
import pytest

from src.adapters.outbound import observability
from src.adapters.outbound.langgraph_triage_agent import LangGraphTriageAgent


@pytest.fixture
def autolog_calls(monkeypatch) -> list:
    calls: list = []
    monkeypatch.setattr(observability, "_autolog_configured", False)
    monkeypatch.setattr(mlflow.langchain, "autolog", lambda **kwargs: calls.append(kwargs))
    return calls


def test_apagada_por_defecto_no_configura_nada(autolog_calls) -> None:
    observability.configure_mlflow_tracing("sqlite:///no-debe-usarse.db", "no-debe-crearse")
    observability.record_trace_attributes({"k": "v"})
    assert not observability.is_mlflow_tracing_enabled()
    assert autolog_calls == []


def test_encendida_configura_autolog_una_sola_vez_y_respeta_el_destino(monkeypatch, autolog_calls) -> None:
    monkeypatch.setenv("MLFLOW_TRACING_ENABLED", "true")

    def _unexpected(*args, **kwargs):
        raise AssertionError("no debe sobrescribir el destino fijado por los evals")

    monkeypatch.setattr(mlflow, "set_tracking_uri", _unexpected)
    monkeypatch.setattr(mlflow, "set_experiment", _unexpected)
    LangGraphTriageAgent()
    LangGraphTriageAgent()
    assert autolog_calls == [{"log_traces": True, "silent": True}]


def test_atributos_sin_span_activo_no_fallan(monkeypatch) -> None:
    monkeypatch.setenv("MLFLOW_TRACING_ENABLED", "true")
    observability.record_trace_attributes({"k": "v"})


_REAL_TRACE = """
import sys
from src.adapters.outbound import observability
from src.adapters.outbound.langgraph_triage_agent import LangGraphTriageAgent
import mlflow
observability.configure_mlflow_tracing(sys.argv[1], "obs-test")
class Agent(LangGraphTriageAgent):
    def _fallback_rule_based(self, state):
        observability.record_trace_attributes({"incident": state["incident_id"], "raro": object()})
        return super()._fallback_rule_based(state)
Agent().classify("INC-1", "El checkout devuelve error 502")
mlflow.flush_trace_async_logging()
[trace] = mlflow.search_traces(return_type="list")
spans = {s.name: s for s in trace.data.spans}
assert {"retrieve_similar_incidents", "reason_triage", "fallback_rule_based"} <= set(spans), list(spans)
assert any(s.attributes.get("incident") == "INC-1" for s in trace.data.spans), "sin atributo"
"""


def test_traza_real_del_grafo_en_proceso_aislado(tmp_path, monkeypatch) -> None:
    """Proceso aparte: el autologging parchea langchain globalmente y contaminaría la suite."""
    monkeypatch.setenv("MLFLOW_TRACING_ENABLED", "true")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[1]))
    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    done = subprocess.run(
        [sys.executable, "-c", _REAL_TRACE, uri], capture_output=True, text=True, cwd=tmp_path
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""  # stdout es JSON-RPC en el servidor MCP
