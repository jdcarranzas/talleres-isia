"""Trazabilidad opt-in de los agentes LangGraph con MLflow (``MLFLOW_TRACING_ENABLED``).

Apagada por defecto: en ese caso ``mlflow`` ni siquiera se importa. Solo los adaptadores
secundarios usan este módulo; el núcleo y los adaptadores primarios no conocen ``mlflow``.
"""

from __future__ import annotations

import os
from typing import Any, Mapping, Optional

_autolog_configured = False


def is_mlflow_tracing_enabled() -> bool:
    return os.environ.get("MLFLOW_TRACING_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


def configure_mlflow_tracing(
    tracking_uri: Optional[str] = None, experiment_name: Optional[str] = None
) -> None:
    """Activa el autologging de LangChain/LangGraph una sola vez; no-op si está apagada.

    Sin argumentos no toca el destino: MLflow resuelve ``MLFLOW_TRACKING_URI`` y
    ``MLFLOW_EXPERIMENT_NAME``, y se respeta el experimento que ya hayan fijado los evals.
    """
    global _autolog_configured
    if not is_mlflow_tracing_enabled():
        return
    import mlflow

    if tracking_uri:
        mlflow.set_tracking_uri(tracking_uri)
    if experiment_name:
        mlflow.set_experiment(experiment_name)
    if not _autolog_configured:
        mlflow.langchain.autolog(log_traces=True, silent=True)  # type: ignore[attr-defined]  # módulo perezoso de mlflow
        _autolog_configured = True


def record_trace_attributes(attributes: Mapping[str, Any]) -> None:
    """Adjunta atributos serializables al span activo; no hace nada si no hay span."""
    if not is_mlflow_tracing_enabled():
        return
    import mlflow

    span = mlflow.get_current_active_span()
    if span is not None:
        span.set_attributes(dict(attributes))
