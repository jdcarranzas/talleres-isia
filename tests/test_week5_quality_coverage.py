"""Semana 5 · Casos borde de dominio y aplicación, derivados del contrato (skill ``qa-test-auditor``).

Valores esperados calculados a mano desde ADR-002, specs/001-003 y los docstrings. Solo se usan dobles en
los puertos externos; la lógica de ``src/domain`` y ``src/application`` siempre es la real.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest

from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.services import (
    IncidentNotFoundError,
    IncidentService,
    RepositoryNotConfiguredError,
    ValidationError,
)
from src.domain.models import DuplicateDetectionResult, Incident, SimilarIncidentMatch
from src.domain.sla_calculator import BUSINESS_TZ, evaluate_sla_status
from src.domain.triage_rules import (
    RuleBasedTriageClassifier,
    classify_incident_report,
    group_duplicates,
)

OUTAGE_502 = "Error 502 en la pasarela: ningún cliente puede pagar"


def nov(day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    """Noviembre de 2026 en hora de Bogotá: 6 = viernes, 7 = sábado, 9 = lunes."""
    return datetime(2026, 11, day, hour, minute, second, tzinfo=BUSINESS_TZ)


NOW = nov(10, 12)


def make_incident(severity: str, created_at: datetime, **overrides) -> Incident:
    values = {
        "incident_id": "INC-1",
        "title": "t",
        "component": "c",
        "severity": severity,
        "status": "OPEN",
        "created_at": created_at,
    }
    return Incident(**{**values, **overrides})


# --- SLA: horario hábil vs. 24/7 (ADR-002) -------------------------------------------------
@pytest.mark.parametrize(
    ("severity", "start", "end", "elapsed"),
    [
        ("P2", nov(6, 17, 30), nov(9, 7, 30), 30),
        ("P0", nov(6, 17, 30), nov(9, 7, 30), 3720),
        ("P3", nov(7, 10), nov(8, 20), 0),
        ("P1", nov(7, 10), nov(8, 20), 2040),
        ("P2", nov(9, 17), nov(10, 9), 120),
        ("P2", nov(9, 6), nov(9, 8, 1), 1),
        ("P2", nov(9, 17, 59), nov(9, 23), 1),
        ("P2", nov(9, 18), nov(10, 8), 0),
        ("P2", nov(9, 17, 59, 30), nov(10, 8, 0, 30), 1),
        ("P2", nov(9, 9), nov(9, 9, 0, 59), 0),
        ("P0", nov(9, 9), nov(9, 9, 0, 59), 0),
        ("P0", nov(9, 9), nov(9, 9), 0),
    ],
    ids=[
        "fin-de-semana-habil",
        "fin-de-semana-24x7",
        "sabado-a-domingo-habil",
        "sabado-a-domingo-24x7",
        "noche",
        "antes-de-abrir",
        "tras-el-cierre",
        "cierre-a-apertura",
        "segundos-entre-dias",
        "menos-de-un-minuto-habil",
        "menos-de-un-minuto-24x7",
        "instante-de-creacion",
    ],
)
def test_sla_elapsed_minutes(severity, start, end, elapsed) -> None:
    assert evaluate_sla_status(make_incident(severity, start), end).elapsed_minutes == elapsed


@pytest.mark.parametrize(
    ("severity", "start", "end", "remaining", "breached", "escalates"),
    [
        # P0 y P1 en sábado por la noche y de madrugada: el reloj no se detiene
        ("P0", nov(7, 23, 30), nov(8, 0, 14), 16, False, False),
        ("P0", nov(7, 23, 30), nov(8, 0, 15), 15, False, True),
        ("P0", nov(7, 23, 30), nov(8, 0, 30), 0, False, True),
        ("P0", nov(7, 23, 30), nov(8, 0, 31), -1, True, False),
        ("P1", nov(7, 10), nov(7, 12, 59), 61, False, False),
        ("P1", nov(7, 10), nov(7, 13), 60, False, True),
        ("P1", nov(7, 10), nov(7, 14), 0, False, True),
        ("P1", nov(7, 10), nov(7, 14, 1), -1, True, False),
        ("P2", nov(9, 8), nov(9, 13, 59), 121, False, False),
        ("P2", nov(9, 8), nov(9, 14), 120, False, True),
        ("P2", nov(9, 8), nov(9, 16), 0, False, True),
        ("P2", nov(9, 8), nov(9, 16, 1), -1, True, False),
        # P3 se reparte en jornadas de 600 minutos
        ("P3", nov(9, 8), nov(10, 15, 59), 361, False, False),
        ("P3", nov(9, 8), nov(10, 16), 360, False, True),
        ("P3", nov(9, 8), nov(11, 12), 0, False, True),
        ("P3", nov(9, 8), nov(11, 12, 1), -1, True, False),
    ],
)
def test_sla_thresholds_escalate_at_75_percent_and_breach_after_limit(
    severity, start, end, remaining, breached, escalates
) -> None:
    result = evaluate_sla_status(make_incident(severity, start), end)
    assert (result.remaining_minutes, result.is_breached, result.requires_escalation) == (
        remaining,
        breached,
        escalates,
    )


@pytest.mark.parametrize(
    ("day", "minutes"),
    [(9, 60), (10, 60), (11, 60), (12, 60), (13, 60), (14, 0), (15, 0)],
    ids=["lun", "mar", "mie", "jue", "vie", "sab", "dom"],
)
def test_sla_business_days_are_monday_to_friday(day, minutes) -> None:
    assert evaluate_sla_status(make_incident("P2", nov(day, 10)), nov(day, 11)).elapsed_minutes == minutes


def test_sla_resolved_incident_is_measured_at_resolution_and_never_escalates() -> None:
    incident = make_incident("P2", nov(9, 8), status="RESOLVED", resolved_at=nov(9, 14))
    result = evaluate_sla_status(incident, nov(30, 12))
    assert (result.elapsed_minutes, result.is_breached, result.requires_escalation) == (360, False, False)


def test_sla_mixes_naive_bogota_and_utc_timestamps() -> None:
    # 22:00 UTC = 17:00 en Bogotá: solo queda una hora hábil
    start = datetime(2026, 11, 9, 22, 0, tzinfo=timezone.utc)
    assert evaluate_sla_status(make_incident("P2", start), datetime(2026, 11, 9, 20, 0)).elapsed_minutes == 60


def test_sla_rejects_end_before_creation_and_unknown_severity() -> None:
    with pytest.raises(ValueError, match="anterior a la creación"):
        evaluate_sla_status(make_incident("P0", nov(9, 8)), nov(9, 7, 59, 59))
    with pytest.raises(ValueError, match="Severidad no válida: P9"):
        evaluate_sla_status(make_incident("P9", nov(9, 8)), nov(9, 9))


# --- Triaje: cada ruta de la matriz (síntoma x alcance x métrica) ---------------------------
@pytest.mark.parametrize(
    ("text", "severity", "team", "scope", "key"),
    [
        (
            "En staging se ven facturas de otra organización con error 500",
            "P0",
            "Security-IAM",
            "non_production",
            "unclassified:tenant_leak",
        ),
        (
            "Error 500 de pagos en el entorno de pruebas para todos los clientes",
            "P3",
            "Backend-Core",
            "non_production",
            "payments-gateway:http-500-outage",
        ),
        (
            "HTTP 503 en el login: ningún usuario entra",
            "P0",
            "Security-IAM",
            "global",
            "auth-identity:http-503-outage",
        ),
        (
            "Error 500 en el dashboard para todos los clientes",
            "P1",
            "Data-DBA",
            "global",
            "reporting-api:http-500-outage",
        ),
        ("Error 500 al abrir mi perfil", "P2", "Platform-SRE", "individual", "unclassified:http-500-outage"),
        (
            "Error 504 intermitente en el dashboard",
            "P1",
            "Data-DBA",
            "shared",
            "reporting-api:http-504-outage",
        ),
        ("Service unavailable en el dashboard", "P1", "Data-DBA", "shared", "reporting-api:http-5xx-outage"),
        ("El pool de conexiones está al 90%", "P1", "Data-DBA", "shared", "database-cluster:connection_pool"),
        (
            "El pool de conexiones está al 89,9 %",
            "P2",
            "Data-DBA",
            "shared",
            "database-cluster:connection_pool",
        ),
        (
            "El pool de conexiones crece sin parar",
            "P2",
            "Data-DBA",
            "shared",
            "database-cluster:connection_pool",
        ),
        (
            "El certificado TLS vence en 2 días",
            "P1",
            "Platform-SRE",
            "shared",
            "infra-certificates:cert_expiry",
        ),
        (
            "El certificado TLS vence en 3 días",
            "P2",
            "Platform-SRE",
            "shared",
            "infra-certificates:cert_expiry",
        ),
        ("El certificado TLS está vencido", "P1", "Platform-SRE", "shared", "infra-certificates:cert_expiry"),
        (
            "El certificado TLS de staging está vencido",
            "P3",
            "Platform-SRE",
            "non_production",
            "infra-certificates:cert_expiry",
        ),
        (
            "El login rechaza las credenciales de todos los usuarios",
            "P0",
            "Security-IAM",
            "global",
            "auth-identity:auth",
        ),
        ("Mi cuenta aparece bloqueada", "P2", "Security-IAM", "individual", "auth-identity:auth"),
        (
            "El dashboard rechaza credenciales de auditores",
            "P2",
            "Security-IAM",
            "shared",
            "reporting-api:auth",
        ),
        ("El dashboard tarda 3 segundos", "P3", "Data-DBA", "shared", "reporting-api:latency"),
        ("El dashboard tarda 3,1 segundos", "P2", "Data-DBA", "shared", "reporting-api:latency"),
        ("El dashboard tarda más de 3 segundos", "P2", "Data-DBA", "shared", "reporting-api:latency"),
        ("El dashboard tarda más de 2 segundos", "P3", "Data-DBA", "shared", "reporting-api:latency"),
        ("El dashboard está lento", "P2", "Data-DBA", "shared", "reporting-api:latency"),
        (
            "La exportación a Excel tarda 20 segundos",
            "P2",
            "Data-DBA",
            "shared",
            "reporting-api:export_latency",
        ),
        ("El color del botón no resalta", "P3", "Platform-SRE", "shared", "frontend-ui:ui"),
        ("No puedo subir una foto", "P2", "Platform-SRE", "individual", "unclassified:other"),
        ("Comportamiento extraño en inventario", "P3", "Platform-SRE", "shared", "unclassified:other"),
    ],
)
def test_triage_severity_matrix(text, severity, team, scope, key) -> None:
    result = classify_incident_report("INC-1", text)
    assert (result.severity, result.recommended_team, result.impact_scope, result.duplicate_group_key) == (
        severity,
        team,
        scope,
        key,
    )


def test_triage_is_insensitive_to_case_accents_and_spacing() -> None:
    result = classify_incident_report("INC-1", "  ERROR \n 502 en la PASARELA:\tNingun Cliente puede pagar ")
    assert (result.severity, result.duplicate_group_key) == ("P0", "payments-gateway:http-502-outage")


def test_triage_matches_whole_words_only() -> None:
    # "página" no es "pago"
    assert classify_incident_report("INC-1", "La página de ayuda no abre").component == "unclassified"


def test_triage_urgency_is_recorded_but_never_raises_severity() -> None:
    calm = classify_incident_report("INC-1", "El color del botón no resalta")
    urgent = classify_incident_report("INC-1", "URGENTE, hoy: el color del botón no resalta, urgente")
    assert (calm.severity, urgent.severity) == ("P3", "P3")
    assert "urgencia" not in calm.rationale
    assert urgent.rationale.endswith("términos de urgencia ignorados: hoy, urgente")


@pytest.mark.xfail(strict=True, reason="Defecto: _extract_days no distingue 'venció hace N' de 'vence en N'")
def test_triage_certificate_expired_days_ago_is_p1() -> None:
    assert classify_incident_report("INC-1", "El certificado TLS venció hace 10 días").severity == "P1"


@pytest.mark.xfail(strict=True, reason="Defecto: 'bad gateway' antes del código pierde el 502 de la clave")
def test_triage_http_code_is_kept_regardless_of_word_order() -> None:
    result = classify_incident_report("INC-1", "Bad Gateway (HTTP 502) en pagos")
    assert result.duplicate_group_key == "payments-gateway:http-502-outage"


def test_group_duplicates_inherits_highest_severity_and_orders_groups() -> None:
    reports = [
        ("INC-1", "Error 502 intermitente en la pasarela"),  # P1
        ("INC-2", "El color del botón no resalta"),  # P3
        ("INC-3", OUTAGE_502),  # P0, misma clave que INC-1
        ("INC-4", "Error 504 intermitente en la pasarela"),  # P1, otro código
        ("INC-5", "Error 500 intermitente en el dashboard"),  # P1 recurrente
        ("INC-6", "Error 500 en el dashboard para todos los clientes"),
    ]
    groups = group_duplicates(classify_incident_report(*report) for report in reports)
    assert [(g.highest_severity, g.incident_ids, g.is_recurrent) for g in groups] == [
        ("P0", ("INC-1", "INC-3"), True),
        ("P1", ("INC-5", "INC-6"), True),
        ("P1", ("INC-4",), False),
        ("P3", ("INC-2",), False),
    ]
    assert group_duplicates([]) == []


def test_group_duplicates_ranks_severity_above_number_of_occurrences() -> None:
    reports = [
        ("INC-1", "El color del botón no resalta"),
        ("INC-2", "El color del botón no resalta"),
        ("INC-3", "El color del botón no resalta"),  # P3 x3
        ("INC-4", "El dashboard está lento"),
        ("INC-5", "El dashboard está lento"),  # P2 x2
        ("INC-6", "Error 504 intermitente en la pasarela"),  # P1 x1
    ]
    groups = group_duplicates(classify_incident_report(*report) for report in reports)
    assert [(g.highest_severity, g.occurrences) for g in groups] == [("P1", 1), ("P2", 2), ("P3", 3)]


def test_rule_based_classifier_labels_strategy_without_changing_the_decision() -> None:
    result = RuleBasedTriageClassifier().classify("INC-1", OUTAGE_502, ["INC-9"])
    assert (result.strategy, result.similar_incident_ids) == ("heuristic_fallback", ("INC-9",))
    assert (result.severity, result.consistency_ratio) == ("P0", 1.0)  # determinista: consistencia total
    assert classify_incident_report("INC-1", OUTAGE_502).strategy == "heuristic"


# --- IncidentService -----------------------------------------------------------------------
class RecordingStore:
    """Doble del puerto semántico: registra llamadas y puede fallar al indexar."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.indexed: list = []
        self.searches: list = []
        self.matches = [SimilarIncidentMatch("INC-7", "t", "c", "OPEN", 0.9, "s")]

    def index_incident(self, *args) -> None:
        if self.fail:
            raise ConnectionError("pgvector caído")
        self.indexed.append(args)

    def search_similar(self, *args):
        self.searches.append(args)
        return self.matches


@pytest.fixture
def repo() -> SQLiteIncidentRepository:
    return SQLiteIncidentRepository(":memory:")


@pytest.fixture
def svc(repo) -> IncidentService:
    return IncidentService(repo, clock=lambda: NOW)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"title": None}, "'title'"),
        ({"title": " \t"}, "'title'"),
        ({"raw_text": None}, "'raw_text'"),
        ({"raw_text": ""}, "'raw_text'"),
        ({"incident_id": "  "}, "'incident_id'"),
        ({"incident_id": ""}, "'incident_id'"),
        ({"status": "open"}, "Estado no válido: open"),
    ],
)
def test_create_rejects_invalid_input_without_persisting(svc, kwargs, message) -> None:
    with pytest.raises(ValidationError, match=message):
        svc.create_incident(**{"title": "t", "raw_text": OUTAGE_502, **kwargs})
    assert svc.get_active_incidents_summary().total_active == 0


@pytest.mark.parametrize(
    ("incident_id", "raw_text", "field"), [(" ", "x", "incident_id"), ("x", None, "raw_text")]
)
def test_triage_rejects_blank_input(svc, incident_id, raw_text, field) -> None:
    with pytest.raises(ValidationError, match=f"'{field}'"):
        svc.triage_incident(incident_id, raw_text)


def test_create_trims_input_and_defaults_to_clock_and_generated_id(svc, repo) -> None:
    created = svc.create_incident("  Caída  ", OUTAGE_502).incident
    assert re.fullmatch(r"INC-[0-9A-F]{8}", created.incident_id)
    stored = repo.get_incident(created.incident_id)
    assert (stored.title, stored.severity, stored.status, stored.created_at, stored.resolved_at) == (
        "Caída",
        "P0",
        "OPEN",
        NOW,
        None,
    )
    assert svc.create_incident("t", OUTAGE_502, incident_id=" INC-9 ").incident.incident_id == "INC-9"


def test_default_clock_is_current_time_in_business_timezone(repo) -> None:
    before = datetime.now(timezone.utc)
    created_at = IncidentService(repo).create_incident("t", OUTAGE_502).incident.created_at
    assert before <= created_at <= datetime.now(timezone.utc)
    assert created_at.utcoffset() == timedelta(hours=-5)


def test_create_resolved_incident_closes_it_at_creation(svc) -> None:
    created = svc.create_incident("t", OUTAGE_502, created_at=datetime(2026, 11, 9, 9), status="RESOLVED")
    assert created.incident.created_at == created.incident.resolved_at == nov(9, 9)


def test_create_reports_only_open_equivalents_as_duplicates(svc) -> None:
    for incident_id, status in [
        ("INC-OPEN", "OPEN"),
        ("INC-PROG", "IN_PROGRESS"),
        ("INC-ESC", "ESCALATION_REQUIRED"),
        ("INC-DONE", "RESOLVED"),
    ]:
        svc.create_incident("t", OUTAGE_502, incident_id=incident_id, status=status)
    svc.create_incident("t", "Error 504 en la pasarela", incident_id="INC-504")

    duplicate = svc.create_incident("t", OUTAGE_502, incident_id="INC-NEW")
    assert duplicate.is_duplicate is True
    assert sorted(duplicate.duplicate_of) == ["INC-ESC", "INC-OPEN", "INC-PROG"]

    unique = svc.create_incident("t", "El color del botón no resalta", incident_id="INC-UI")
    assert (unique.is_duplicate, unique.duplicate_of) == (False, ())


def test_create_does_not_report_itself_as_duplicate_when_resent(svc) -> None:
    svc.create_incident("t", OUTAGE_502, incident_id="INC-1")
    assert svc.create_incident("t", OUTAGE_502, incident_id="INC-1").duplicate_of == ()


def test_create_uses_the_configured_detector_and_persists_the_duplicate(repo) -> None:
    received: list = []

    class Detector:
        def detect_open_duplicates(self, *args):
            received.append((*args, repo.get_incident("INC-2")))
            return DuplicateDetectionResult(True, ["INC-SEM"], "langgraph_semantic", "r", ["INC-SEM"])

    service = IncidentService(repo, clock=lambda: NOW, duplicate_detector=Detector())
    service.create_incident("t", OUTAGE_502, incident_id="INC-1")
    received.clear()
    result = service.create_incident(" t ", OUTAGE_502, incident_id="INC-2")
    # El detector manda sobre la clave (que habría devuelto INC-1) y corre antes de guardar
    assert (result.is_duplicate, result.duplicate_of) == (True, ("INC-SEM",))
    assert received == [("INC-2", "t", OUTAGE_502, "payments-gateway:http-502-outage", None)]
    # Un duplicado se registra igual: nunca se pierde el reporte
    assert repo.get_incident("INC-2").severity == "P0"


def test_create_indexes_the_report_and_survives_index_failure(repo, capsys) -> None:
    store = RecordingStore()
    IncidentService(repo, clock=lambda: NOW, semantic_store=store).create_incident(
        "t", f" {OUTAGE_502} ", incident_id="INC-1"
    )
    assert store.indexed == [("INC-1", "t", OUTAGE_502, "payments-gateway", "OPEN")]

    broken = IncidentService(repo, clock=lambda: NOW, semantic_store=RecordingStore(fail=True))
    broken.create_incident("t", OUTAGE_502, incident_id="INC-2")
    assert repo.get_incident("INC-2").incident_id == "INC-2"
    output = capsys.readouterr()
    assert "INC-2" in output.err and "ConnectionError" in output.err
    assert output.out == ""  # stdout está reservado a JSON-RPC en el servidor MCP


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"query": " "}, "'query'"),
        ({"limit": 0}, "'limit'"),
        ({"limit": -1}, "'limit'"),
        ({"min_similarity": -0.01}, "'min_similarity'"),
        ({"min_similarity": 1.01}, "'min_similarity'"),
    ],
)
def test_search_rejects_invalid_arguments_before_querying(kwargs, message) -> None:
    store = RecordingStore()
    with pytest.raises(ValidationError, match=message):
        IncidentService(semantic_store=store).search_similar_incidents(**{"query": "pagos", **kwargs})
    assert store.searches == []


def test_search_forwards_trimmed_query_limits_and_defaults() -> None:
    store = RecordingStore()
    service = IncidentService(semantic_store=store)
    assert service.search_similar_incidents(" pagos ") == store.matches
    service.search_similar_incidents("pagos", 1, False, "INC-1", 0.0)
    service.search_similar_incidents("pagos", min_similarity=1.0)
    assert store.searches == [
        ("pagos", 5, True, None, 0.45),
        ("pagos", 1, False, "INC-1", 0.0),
        ("pagos", 5, True, None, 1.0),
    ]


def test_search_without_semantic_store_is_a_validation_error(svc) -> None:
    with pytest.raises(ValidationError, match="no está configurada"):
        svc.search_similar_incidents("pagos")


def test_sla_audit_unknown_incident_raises_not_found(svc) -> None:
    with pytest.raises(IncidentNotFoundError, match="INC-404"):
        svc.evaluate_incident_sla("INC-404")
    with pytest.raises(ValidationError, match="'incident_id'"):
        svc.evaluate_incident_sla(" ")


def test_sla_audit_reference_time_boundaries(svc) -> None:
    svc.create_incident("t", OUTAGE_502, incident_id="INC-1", created_at=nov(10, 11))
    assert svc.evaluate_incident_sla("INC-1").elapsed_minutes == 60  # usa el reloj
    assert svc.evaluate_incident_sla("INC-1", nov(10, 11)).elapsed_minutes == 0
    with pytest.raises(ValidationError, match="reference_time"):
        svc.evaluate_incident_sla("INC-1", nov(10, 11) - timedelta(seconds=1))


def test_sla_audit_of_resolved_incident_ignores_earlier_reference(svc, repo) -> None:
    repo.save_incident(make_incident("P0", nov(9, 9), status="RESOLVED", resolved_at=nov(9, 9, 20)))
    assert svc.evaluate_incident_sla("INC-1", nov(9, 8)).elapsed_minutes == 20


def test_sla_audit_translates_corrupt_data_to_validation_error(svc, repo) -> None:
    repo.save_incident(make_incident("P0", nov(9, 9), status="RESOLVED", resolved_at=nov(9, 8)))
    with pytest.raises(ValidationError, match="anterior a la creación"):
        svc.evaluate_incident_sla("INC-1")


def test_summary_counts_active_incidents_and_breaches(svc, repo) -> None:
    for incident_id, created_at, status in [
        ("INC-LATE", nov(10, 10, 59), "OPEN"),  # 61 min en P0: incumplido
        ("INC-EDGE", nov(10, 11), "IN_PROGRESS"),  # 60 min: al límite, sin incumplir
        ("INC-FUTURE", nov(10, 13), "OPEN"),
        ("INC-DONE", nov(9, 8), "RESOLVED"),
    ]:
        repo.save_incident(
            make_incident(
                "P0", created_at, incident_id=incident_id, status=status, component="payments-gateway"
            )
        )
    summary = svc.get_active_incidents_summary(" payments-gateway ")
    assert (summary.component_filter, summary.total_active, summary.breached_count) == (
        "payments-gateway",
        3,
        1,
    )
    assert {
        i.incident_id: (i.elapsed_minutes, i.is_breached, i.requires_escalation) for i in summary.incidents
    } == {
        "INC-LATE": (61, True, False),
        "INC-EDGE": (60, False, True),
        "INC-FUTURE": (0, False, False),
    }
    assert svc.get_active_incidents_summary("otro").total_active == 0
    blank = svc.get_active_incidents_summary("  ", datetime(2026, 11, 10, 11, 30))
    assert (blank.component_filter, blank.total_active, blank.reference_time) == (None, 3, nov(10, 11, 30))


@pytest.mark.parametrize(
    "use_case",
    [
        lambda s: s.create_incident("t", OUTAGE_502),
        lambda s: s.get_active_incidents_summary(),
        lambda s: s.evaluate_incident_sla("INC-1"),
    ],
    ids=["create", "summary", "sla"],
)
def test_persistent_use_cases_require_a_repository(use_case) -> None:
    with pytest.raises(RepositoryNotConfiguredError, match="IncidentRepositoryPort"):
        use_case(IncidentService())


def test_triage_works_without_repository_and_health_reports_false(svc) -> None:
    assert IncidentService().triage_incident(" INC-1 ", OUTAGE_502).incident_id == "INC-1"
    assert IncidentService().check_health() is False
    assert svc.check_health() is True
