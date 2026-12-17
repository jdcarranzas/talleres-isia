"""Pruebas offline de Semana 3: MCP + detección de duplicados con LangGraph.

Todo corre sin Google AI ni Docker: se usa un doble en memoria de
IncidentSemanticSearchPort (coseno simple en Python) y verificadores LLM falsos
deterministas inyectados en LangGraphDuplicateDetector.
"""

from __future__ import annotations

import math
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import pytest

from src.adapters.inbound import mcp_server
from src.adapters.outbound.langgraph_duplicate_detector import LangGraphDuplicateDetector
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.services import IncidentService
from src.domain.models import Incident, SimilarIncidentMatch
from src.domain.sla_calculator import BUSINESS_TZ

REPO_ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=BUSINESS_TZ)


def _tokens(text: str) -> Counter[str]:
    return Counter(re.findall(r"\w+", text.lower()))


def _cosine(a: str, b: str) -> float:
    va, vb = _tokens(a), _tokens(b)
    dot = sum(va[k] * vb.get(k, 0) for k in va)
    na = math.sqrt(sum(v * v for v in va.values()))
    nb = math.sqrt(sum(v * v for v in vb.values()))
    if not na or not nb:
        return 0.0
    return dot / (na * nb)


@dataclass
class InMemorySemanticStore:
    """Doble en memoria de IncidentSemanticSearchPort con coseno simple."""

    docs: Dict[str, Dict[str, str]] = field(default_factory=dict)

    def index_incident(
        self, incident_id: str, title: str, raw_text: str, component: str, status: str
    ) -> None:
        self.docs[incident_id] = {
            "incident_id": incident_id,
            "title": title,
            "raw_text": raw_text,
            "component": component,
            "status": status,
        }

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> List[SimilarIncidentMatch]:
        open_statuses = {"OPEN", "IN_PROGRESS", "ESCALATION_REQUIRED"}
        matches: List[SimilarIncidentMatch] = []
        for doc in self.docs.values():
            if exclude_incident_id and doc["incident_id"] == exclude_incident_id:
                continue
            if only_open and doc["status"] not in open_statuses:
                continue
            corpus = f"{doc['title']}\n{doc['raw_text']}"
            score = _cosine(query_text, corpus)
            if score < min_similarity:
                continue
            matches.append(
                SimilarIncidentMatch(
                    incident_id=doc["incident_id"],
                    title=doc["title"],
                    component=doc["component"],
                    status=doc["status"],  # type: ignore[arg-type]  # literal del corpus de prueba
                    similarity_score=score,
                    snippet=doc["raw_text"][:160],
                )
            )
        matches.sort(key=lambda m: m.similarity_score, reverse=True)
        return matches[:limit]


@dataclass
class FakeVerifier:
    duplicate_ids: List[str]
    rationale: str = "Veredicto falso determinista."
    calls: int = 0

    def invoke(self, prompt) -> object:
        self.calls += 1
        return type(
            "Verdict",
            (),
            {"duplicate_ids": list(self.duplicate_ids), "rationale": self.rationale},
        )()


class FailingVerifier:
    def __init__(self) -> None:
        self.calls = 0

    def invoke(self, prompt) -> object:
        self.calls += 1
        raise RuntimeError("LLM timeout simulado")


def _seed_open_incident(
    repo: SQLiteIncidentRepository, store: InMemorySemanticStore, incident: Incident, raw_text: str
) -> None:
    repo.save_incident(incident)
    store.index_incident(incident.incident_id, incident.title, raw_text, incident.component, incident.status)


def test_ruff_hexagonal_boundaries_zero_errors() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "src/"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_langgraph_detects_paraphrased_duplicate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    repo = SQLiteIncidentRepository(":memory:")
    store = InMemorySemanticStore()
    raw_3101 = (
        "El servicio de pagos devuelve error 502 al procesar transacciones con tarjeta "
        "de credito en checkout para todos los clientes"
    )
    _seed_open_incident(
        repo,
        store,
        Incident(
            incident_id="INC-3101",
            title="Error 502 en pasarela de pagos",
            component="payments-gateway",
            severity="P0",
            status="OPEN",
            created_at=NOW,
            resolved_at=None,
            recommended_team="payments-oncall",
            duplicate_group_key="payments-gateway:http-502-bad-gateway",
        ),
        raw_3101,
    )

    detector = LangGraphDuplicateDetector(store, repo)
    fake = FakeVerifier(duplicate_ids=["INC-3101"], rationale="Misma falla 502 en pagos.")
    detector._structured_verifier = fake

    result = detector.detect_open_duplicates(
        "INC-3102",
        "Falla 502 procesando pagos con tarjeta",
        "El servicio de pagos devuelve error 502 al procesar pagos con tarjeta "
        "de credito en checkout para todos los usuarios",
        "payments-gateway:http-502-bad-gateway",
    )

    assert result.is_duplicate is True
    assert result.duplicate_of == ["INC-3101"]
    assert result.strategy == "langgraph_semantic"
    assert "INC-3101" in result.candidate_ids
    assert fake.calls == 1


def test_langgraph_rejects_semantic_false_positive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    repo = SQLiteIncidentRepository(":memory:")
    store = InMemorySemanticStore()
    _seed_open_incident(
        repo,
        store,
        Incident(
            incident_id="INC-R1",
            title="Redis no responde por conexiones agotadas",
            component="redis-cache",
            severity="P1",
            status="OPEN",
            created_at=NOW,
            resolved_at=None,
            recommended_team="platform-oncall",
            duplicate_group_key="redis-cache:connection-issue",
        ),
        "Redis no responde porque el pool de conexiones está agotado y los clientes "
        "reciben timeout al consultar cache de sesiones",
    )

    detector = LangGraphDuplicateDetector(store, repo)
    fake = FakeVerifier(duplicate_ids=[], rationale="Síntoma Redis distinto, no misma causa raíz.")
    detector._structured_verifier = fake

    result = detector.detect_open_duplicates(
        "INC-R2",
        "Redis pierde claves por expiración",
        "Redis no responde como se espera porque las claves de cache de sesiones "
        "expiran y los clientes reciben datos vacios al consultar cache",
        "redis-cache:expiration-issue",
    )

    assert result.is_duplicate is False
    assert result.duplicate_of == []
    assert result.strategy == "langgraph_semantic"
    assert "INC-R1" in result.candidate_ids
    assert fake.calls == 1


def test_langgraph_short_circuit_without_candidates_and_llm_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    repo = SQLiteIncidentRepository(":memory:")
    store = InMemorySemanticStore()
    detector = LangGraphDuplicateDetector(store, repo)
    fake = FakeVerifier(duplicate_ids=["SHOULD-NOT-CALL"])
    detector._structured_verifier = fake

    short_circuit = detector.detect_open_duplicates(
        "INC-NEW-1",
        "Error 502 en pagos",
        "El gateway de pagos responde 502 en checkout",
        "payments-gateway:http-502-bad-gateway",
    )

    assert short_circuit.is_duplicate is False
    assert short_circuit.strategy == "semantic_short_circuit"
    assert short_circuit.candidate_ids == []
    assert fake.calls == 0

    _seed_open_incident(
        repo,
        store,
        Incident(
            incident_id="INC-OPEN-1",
            title="Error 502 en pagos",
            component="payments-gateway",
            severity="P0",
            status="OPEN",
            created_at=NOW,
            resolved_at=None,
            recommended_team="payments-oncall",
            duplicate_group_key="payments-gateway:http-502-bad-gateway",
        ),
        "El gateway de pagos responde 502 en checkout para tarjetas",
    )
    failing_detector = LangGraphDuplicateDetector(store, repo)
    failing = FailingVerifier()
    failing_detector._structured_verifier = failing

    fallback = failing_detector.detect_open_duplicates(
        "INC-NEW-2",
        "Error 502 en pagos",
        "El gateway de pagos responde 502 en checkout para tarjetas de credito",
        "payments-gateway:http-502-bad-gateway",
    )

    assert fallback.strategy == "heuristic_fallback"
    assert fallback.is_duplicate is True
    assert "INC-OPEN-1" in fallback.duplicate_of
    assert failing.calls == 1


def test_mcp_tools_create_incident_and_search_similar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    repo = SQLiteIncidentRepository(":memory:")
    store = InMemorySemanticStore()
    detector = LangGraphDuplicateDetector(store, repo)
    detector._structured_verifier = FakeVerifier(duplicate_ids=[], rationale="Sin duplicados.")
    service = IncidentService(repo, clock=lambda: NOW, semantic_store=store, duplicate_detector=detector)
    monkeypatch.setattr(mcp_server, "_service", lambda: service)

    created = mcp_server.create_incident(
        title="Error 502 en pagos",
        raw_text="El gateway de pagos devuelve 502 al procesar tarjetas en checkout",
        incident_id="INC-MCP-1",
        created_at="2026-11-20T12:00:00-05:00",
    )
    assert created["incident_id"] == "INC-MCP-1"
    assert created["status"] == "OPEN"
    assert created["component"] == "payments-gateway"
    assert "is_duplicate" in created

    search = mcp_server.search_similar_incidents(
        query="pagos tarjeta checkout devuelve 502 gateway",
        limit=5,
        only_open=True,
    )
    assert search["total"] >= 1
    assert search["limit"] == 5
    assert search["only_open"] is True
    match = search["matches"][0]
    assert match["incident_id"] == "INC-MCP-1"
    assert set(match.keys()) == {
        "incident_id",
        "title",
        "component",
        "status",
        "similarity_score",
        "snippet",
        "untrusted_content_warning",
    }
    assert 0.0 <= match["similarity_score"] <= 1.0
