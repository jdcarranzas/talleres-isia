"""Aceptación BDD — specs/005-langgraph-triage-agent/spec.md (1 escenario = 1 prueba).

100 % offline: doble en memoria de IncidentSemanticSearchPort y LLM falso determinista
inyectado en LangGraphTriageAgent. Sin red, sin Docker y sin credenciales reales.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from src.adapters.inbound import cli, mcp_server
from src.adapters.inbound.api.app import create_app
from src.adapters.outbound.factory import create_incident_service
from src.adapters.outbound.langgraph_triage_agent import (
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)
from src.application.ports import TriageClassifierPort
from src.application.services import IncidentService
from src.domain.models import Incident, SimilarIncidentMatch
from src.domain.triage_rules import classify_incident_report
from tests.conftest import FIXED_NOW, PAYMENTS_502_OUTAGE

CHECKOUT_PARAPHRASE = (
    "Desde las 9:00 el checkout rechaza todas las compras con tarjeta; no ingresa ningún cobro en la tienda."
)
HISTORIC_ID = "INC-2901"
HISTORIC_KEY = "payments-gateway:checkout-card-declines"


# --- Dobles de prueba -------------------------------------------------------------
def _cosine(a: str, b: str) -> float:
    va, vb = Counter(re.findall(r"\w+", a.lower())), Counter(re.findall(r"\w+", b.lower()))
    dot = sum(va[k] * vb.get(k, 0) for k in va)
    norm = math.sqrt(sum(v * v for v in va.values())) * math.sqrt(sum(v * v for v in vb.values()))
    return dot / norm if norm else 0.0


@dataclass
class InMemoryHistory:
    """Doble de IncidentSemanticSearchPort: coseno por tokens, registra cada consulta."""

    docs: Dict[str, Dict[str, str]] = field(default_factory=dict)
    calls: List[Dict[str, Any]] = field(default_factory=list)
    fail: bool = False

    def index_incident(self, incident_id, title, raw_text, component, status) -> None:
        self.docs[incident_id] = dict(
            incident_id=incident_id, title=title, raw_text=raw_text, component=component, status=status
        )

    def search_similar(
        self, query_text, limit=5, only_open=True, exclude_incident_id=None, min_similarity=0.45
    ) -> List[SimilarIncidentMatch]:
        self.calls.append(
            dict(limit=limit, only_open=only_open, exclude=exclude_incident_id, min=min_similarity)
        )
        if self.fail:
            raise ConnectionError("pgvector inaccesible (simulado)")
        matches = []
        for doc in self.docs.values():
            if doc["incident_id"] == exclude_incident_id:
                continue
            if only_open and doc["status"] == "RESOLVED":
                continue
            score = _cosine(query_text, f"{doc['title']}\n{doc['raw_text']}")
            if score >= min_similarity:
                matches.append(
                    SimilarIncidentMatch(
                        doc["incident_id"],
                        doc["title"],
                        doc["component"],
                        doc["status"],  # type: ignore[arg-type]  # literal del corpus de prueba
                        score,
                        doc["raw_text"][:160],
                    )
                )
        return sorted(matches, key=lambda m: m.similarity_score, reverse=True)[:limit]


class FakeTriageLLM:
    """LLM estructurado falso: decisión fija, error simulado o eco del historial del prompt."""

    def __init__(
        self, decision: Optional[dict] = None, error: Optional[Exception] = None, echo_history: bool = False
    ) -> None:
        self.decision, self.error, self.echo_history = decision, error, echo_history
        self.prompts: List[str] = []

    @property
    def calls(self) -> int:
        return len(self.prompts)

    def invoke(self, prompt) -> SimpleNamespace:
        human = prompt[-1][1]
        self.prompts.append(human)
        if self.error is not None:
            raise self.error
        decision = dict(self.decision or {})
        if self.echo_history:
            decision["component"] = re.search(r"componente=(\S+)", human).group(1)
            decision["recommended_team"] = re.search(r"equipo=(\S+)", human).group(1)
            decision["symptom_signature"] = re.search(r"clave=[^:\s]+:(\S+)", human).group(1)
        return SimpleNamespace(**decision)


AGENT_P0 = dict(
    severity="P0",
    component="payments-gateway",
    recommended_team="Backend-Core",
    symptom_category="other",
    impact_scope="global",
    symptom_signature="checkout-card-declines",
    rationale="Ningún cobro entra: indisponibilidad global del checkout de pagos.",
)


@pytest.fixture
def gemini_key(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-offline")


@pytest.fixture
def history(repository) -> InMemoryHistory:
    """Historial con un incidente RESUELTO parecido al reporte parafraseado."""
    store = InMemoryHistory()
    raw = "El checkout rechaza todas las compras con tarjeta y no ingresa ningún cobro"
    repository.save_incident(
        Incident(
            incident_id=HISTORIC_ID,
            title="Checkout rechaza tarjetas",
            component="payments-gateway",
            severity="P0",
            status="RESOLVED",
            created_at=FIXED_NOW,
            resolved_at=FIXED_NOW,
            recommended_team="Backend-Core",
            duplicate_group_key=HISTORIC_KEY,
        )
    )
    store.index_incident(HISTORIC_ID, "Checkout rechaza tarjetas", raw, "payments-gateway", "RESOLVED")
    return store


def _agent_service(repository, store, llm) -> IncidentService:
    agent = LangGraphTriageAgent(store, repository, structured_llm=llm)
    return IncidentService(repository, clock=lambda: FIXED_NOW, semantic_store=store, triage_classifier=agent)


# --- Escenario 1 ------------------------------------------------------------------
def test_bdd_s1_triaje_agentico_de_reporte_parafraseado(gemini_key, repository):
    # Given un reporte de caída de cobros sin "502" ni "urgente" y el servicio de IA disponible
    assert "502" not in CHECKOUT_PARAPHRASE and "urgente" not in CHECKOUT_PARAPHRASE.lower()
    assert classify_incident_report("X", CHECKOUT_PARAPHRASE).severity == "P3"  # reglas lo subestiman
    llm = FakeTriageLLM(decision=AGENT_P0)
    client = TestClient(create_app(_agent_service(repository, InMemoryHistory(), llm)))
    # When soporte solicita el triaje
    response = client.post(
        "/api/v1/incidents/triage", json={"incident_id": "INC-3102", "raw_text": CHECKOUT_PARAPHRASE}
    )
    # Then P0, payments-gateway, Backend-Core con strategy="langgraph_agent"
    assert response.status_code == 200
    data = response.json()
    assert (data["severity"], data["component"], data["recommended_team"]) == (
        "P0",
        "payments-gateway",
        "Backend-Core",
    )
    assert data["strategy"] == "langgraph_agent"
    assert data["duplicate_group_key"] == HISTORIC_KEY
    assert llm.calls == 1


def test_bdd_s1b_grafo_con_nodos_de_recuperacion_razonamiento_y_fallback():
    nodes = set(LangGraphTriageAgent()._graph.get_graph().nodes)
    assert {"retrieve_similar_incidents", "reason_triage", "fallback_rule_based"} <= nodes
    assert isinstance(LangGraphTriageAgent(), TriageClassifierPort)
    assert isinstance(RuleBasedTriageClassifier(), TriageClassifierPort)


# --- Escenario 2 ------------------------------------------------------------------
def test_bdd_s2_enriquecimiento_con_incidentes_historicos_similares(gemini_key, repository, history):
    # Given un incidente RESUELTO parecido en el historial semántico
    llm = FakeTriageLLM(decision=AGENT_P0 | {"component": "x", "recommended_team": "y"}, echo_history=True)
    service = _agent_service(repository, history, llm)
    # When llega un reporte parecido para triaje
    result = service.triage_incident("INC-3102", CHECKOUT_PARAPHRASE)
    # Then se consulta el historial (abiertos y resueltos, 3, >= 0.45) antes de clasificar
    assert history.calls == [dict(limit=3, only_open=False, exclude="INC-3102", min=0.45)]
    assert HISTORIC_ID in llm.prompts[0]
    # And sus IDs vuelven en similar_incident_ids, coherentes con la clasificación
    assert result.similar_incident_ids == (HISTORIC_ID,)
    assert (result.component, result.recommended_team) == ("payments-gateway", "Backend-Core")
    assert result.duplicate_group_key == HISTORIC_KEY
    assert result.strategy == "langgraph_agent"


@pytest.mark.parametrize("store", [InMemoryHistory(fail=True), InMemoryHistory()], ids=["falla", "vacio"])
def test_bdd_s2b_historial_vacio_o_con_error_no_aborta(gemini_key, repository, store):
    # Given un historial que falla o está vacío
    llm = FakeTriageLLM(decision=AGENT_P0)
    # When llega el reporte / Then el agente clasifica igualmente sin referencias
    result = _agent_service(repository, store, llm).triage_incident("INC-3102", CHECKOUT_PARAPHRASE)
    assert result.strategy == "langgraph_agent"
    assert result.similar_incident_ids == ()
    assert "Sin incidentes históricos" in llm.prompts[0]


# --- Escenario 3 ------------------------------------------------------------------
@pytest.mark.parametrize(
    ("has_key", "llm"),
    [
        (False, FakeTriageLLM(decision=AGENT_P0)),
        (True, FakeTriageLLM(error=RuntimeError("503 del proveedor"))),
        (True, FakeTriageLLM(error=TimeoutError("timeout"))),
        (True, FakeTriageLLM(decision=AGENT_P0 | {"severity": "P9"})),
        (True, FakeTriageLLM(decision=AGENT_P0 | {"recommended_team": "Payments-Oncall"})),
    ],
    ids=["sin_clave", "error", "timeout", "severidad_invalida", "equipo_invalido"],
)
def test_bdd_s3_fallback_automatico_ante_fallo_o_ausencia_de_credenciales(
    monkeypatch, repository, has_key, llm
):
    # Given falta GEMINI_API_KEY, el modelo falla/agota el tiempo o propone valores inválidos
    if has_key:
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-offline")
    client = TestClient(create_app(_agent_service(repository, InMemoryHistory(), llm)))
    # When soporte solicita el triaje del reporte de pasarela 502
    response = client.post(
        "/api/v1/incidents/triage", json={"incident_id": "INC-1001", "raw_text": PAYMENTS_502_OUTAGE}
    )
    # Then clasificación válida idéntica a las reglas, strategy="heuristic_fallback", sin error
    assert response.status_code == 200
    data = response.json()
    rules = classify_incident_report("INC-1001", PAYMENTS_502_OUTAGE)
    assert (data["severity"], data["component"], data["recommended_team"]) == (
        "P0",
        "payments-gateway",
        "Backend-Core",
    )
    assert data["duplicate_group_key"] == rules.duplicate_group_key
    assert data["strategy"] == "heuristic_fallback"
    assert "respaldo determinista" in data["rationale"]
    assert llm.calls == (1 if has_key else 0)


def test_bdd_s3b_fabrica_elige_clasificador_segun_credenciales(monkeypatch):
    # Given falta GEMINI_API_KEY / When se compone el servicio / Then reglas con heuristic_fallback
    service = create_incident_service("sqlite:///:memory:")
    assert isinstance(service._triage_classifier, RuleBasedTriageClassifier)
    assert service.triage_incident("INC-1", PAYMENTS_502_OUTAGE).strategy == "heuristic_fallback"
    # Given GEMINI_API_KEY presente / Then se inyecta el agente (sin llamar a la red al construir)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-offline")
    assert isinstance(create_incident_service("sqlite:///:memory:")._triage_classifier, LangGraphTriageAgent)


# --- Escenario 4 ------------------------------------------------------------------
@pytest.mark.parametrize(("incident_id", "raw_text"), [("   ", CHECKOUT_PARAPHRASE), ("INC-4", "  ")])
def test_bdd_s4_rechazo_de_entradas_vacias_antes_del_agente(
    gemini_key, monkeypatch, cli_runner, repository, incident_id, raw_text
):
    # Given un incidente o texto vacío y un servicio agéntico
    store, llm = InMemoryHistory(), FakeTriageLLM(decision=AGENT_P0)
    service = _agent_service(repository, store, llm)
    client = TestClient(create_app(service))
    monkeypatch.setattr(cli, "_service", lambda: service)
    monkeypatch.setattr(mcp_server, "_service", lambda: service)
    # When se solicita triaje o registro por REST, CLI o MCP
    api_triage = client.post(
        "/api/v1/incidents/triage", json={"incident_id": incident_id, "raw_text": raw_text}
    )
    api_create = client.post(
        "/api/v1/incidents", json={"title": "t", "raw_text": raw_text, "incident_id": incident_id}
    )
    cli_triage = cli_runner.invoke(cli.app, ["triage", "--incident-id", incident_id, "--raw-text", raw_text])
    cli_create = cli_runner.invoke(
        cli.app, ["create", "--title", "t", "--raw-text", raw_text, "--incident-id", incident_id]
    )
    # Then 422 / código 1 / error de herramienta
    assert (api_triage.status_code, api_create.status_code) == (422, 422)
    assert (cli_triage.exit_code, cli_create.exit_code) == (1, 1)
    with pytest.raises(ToolError):
        mcp_server.triage_incident(incident_id, raw_text)
    with pytest.raises(ToolError):
        mcp_server.create_incident(title="t", raw_text=raw_text, incident_id=incident_id)
    # And sin consultar historial, modelo ni almacenamiento
    assert store.calls == [] and llm.calls == 0
    assert repository.list_active_incidents() == []


# --- Escenario 5 ------------------------------------------------------------------
def test_bdd_s5_paridad_rest_cli_mcp(gemini_key, monkeypatch, cli_runner, repository, history):
    # Given el mismo servicio de triaje agéntico detrás de los tres canales
    service = _agent_service(repository, history, FakeTriageLLM(decision=AGENT_P0))
    client = TestClient(create_app(service))
    monkeypatch.setattr(cli, "_service", lambda: service)
    monkeypatch.setattr(mcp_server, "_service", lambda: service)
    # When se clasifica el mismo reporte por REST, CLI y MCP
    rest = client.post(
        "/api/v1/incidents/triage", json={"incident_id": "INC-3102", "raw_text": CHECKOUT_PARAPHRASE}
    )
    cli_out = cli_runner.invoke(
        cli.app, ["triage", "--incident-id", "INC-3102", "--raw-text", CHECKOUT_PARAPHRASE]
    )
    mcp_out = mcp_server.triage_incident("INC-3102", CHECKOUT_PARAPHRASE)
    # Then los tres devuelven exactamente el mismo contrato con strategy y similar_incident_ids
    assert rest.status_code == 200 and cli_out.exit_code == 0, cli_out.output
    assert rest.json() == json.loads(cli_out.stdout) == mcp_out
    assert mcp_out["strategy"] == "langgraph_agent"
    assert mcp_out["similar_incident_ids"] == [HISTORIC_ID]

    # When se registra por REST, CLI y MCP
    created = [
        client.post(
            "/api/v1/incidents",
            json={"incident_id": "INC-5001", "title": "Checkout caído", "raw_text": CHECKOUT_PARAPHRASE},
        ).json(),
        json.loads(
            cli_runner.invoke(
                cli.app,
                [
                    "create",
                    "--incident-id",
                    "INC-5002",
                    "--title",
                    "Checkout caído",
                    "--raw-text",
                    CHECKOUT_PARAPHRASE,
                ],
            ).stdout
        ),
        mcp_server.create_incident(
            title="Checkout caído", raw_text=CHECKOUT_PARAPHRASE, incident_id="INC-5003"
        ),
    ]
    # Then misma clasificación, triage_strategy y referencias históricas en los tres canales
    for item in created:
        assert item["triage_strategy"] == "langgraph_agent"
        assert "strategy" not in item
        assert (item["severity"], item["component"], item["recommended_team"]) == (
            "P0",
            "payments-gateway",
            "Backend-Core",
        )
        assert HISTORIC_ID in item["similar_incident_ids"] and len(item["similar_incident_ids"]) <= 3
        assert item["status"] == "OPEN" and "is_duplicate" in item


def test_bdd_s5b_compatibilidad_servicio_sin_clasificador(client):
    # Given el servicio de Semanas 1–2 sin clasificador configurado
    # When se clasifica / Then contrato previo intacto + campos aditivos por defecto
    data = client.post(
        "/api/v1/incidents/triage", json={"incident_id": "INC-1", "raw_text": PAYMENTS_502_OUTAGE}
    ).json()
    assert data["strategy"] == "heuristic" and data["similar_incident_ids"] == []
    assert {
        "incident_id",
        "severity",
        "component",
        "recommended_team",
        "symptom_category",
        "impact_scope",
        "rationale",
        "consistency_ratio",
        "duplicate_group_key",
    } <= set(data)
