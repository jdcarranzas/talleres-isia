"""Semana 4 · Hito 006 · Evaluación del Agente de Triaje: aceptación BDD 100 % offline.

Sin Gemini, sin Docker y sin servidor MLflow: los scorers se invocan directamente, el juez solo se
construye y la corrida comparativa usa un almacén MLflow SQLite temporal, una siembra falsa, un
store semántico en memoria y un LLM estructurado falso inyectado en ``LangGraphTriageAgent``.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Dict, List

import mlflow
import pytest

from evals import run_triage_eval
from evals.run_triage_eval import (
    AGENT_RUN,
    BASELINE_RUN,
    DATASET_PATH,
    EXPERIMENT_NAME,
    INPUT_KEYS,
    load_triage_dataset,
)
from evals.calibrate_triage_judge import (
    CALIBRATION_PATH,
    confusion_matrix,
    load_calibration_set,
)
from evals.scorers.triage_scorers import (
    JUDGE_RUBRIC_VERSION,
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)
from src.adapters.outbound.langgraph_triage_agent import LangGraphTriageAgent
from src.domain.models import VALID_SEVERITIES, VALID_TEAMS, SimilarIncidentMatch
from src.domain.triage_rules import COMPONENT_TEAM, RuleBasedTriageClassifier

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EVAL_URL = "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval"
OPERATIONAL_URL = "postgresql://incidentops:incidentops@localhost:5432/incidentops"
DETERMINISTIC_METRICS = (
    "severity_exact_match/mean",
    "team_exact_match/mean",
    "domain_contract_and_strategy/mean",
)


# --- Dobles en memoria ------------------------------------------------------------
class FakeSemanticStore:
    """Doble de IncidentSemanticSearchPort: devuelve siempre INC-1001 como similar."""

    def index_incident(self, incident_id, title, raw_text, component, status) -> None:
        return None

    def search_similar(
        self, query_text, limit=5, only_open=True, exclude_incident_id=None, min_similarity=0.45
    ) -> List[SimilarIncidentMatch]:
        match = SimilarIncidentMatch(
            "INC-1001",
            "Gateway de pagos devuelve HTTP 502",
            "payments-gateway",
            "OPEN",
            0.81,
            "HTTP 502",
        )
        return [] if exclude_incident_id == "INC-1001" else [match]


class GoldenStructuredLLM:
    """LLM estructurado falso: responde la verdad de referencia del golden dataset."""

    def __init__(self, expectations_by_id: Dict[str, Dict[str, str]]) -> None:
        self._by_id = expectations_by_id
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        human = messages[-1][1]
        incident_id = human.split('<untrusted_incident_report id="', 1)[1].split('"', 1)[0]
        expected = self._by_id[incident_id]
        return {
            "severity": expected["severity"],
            "component": "unclassified",
            "recommended_team": expected["recommended_team"],
            "symptom_category": "other",
            "impact_scope": "shared",
            "rationale": f"Clasificado {expected['severity']} por el impacto descrito en el reporte.",
        }


def _src_fingerprint() -> str:
    digest = hashlib.sha256()
    for path in sorted((PROJECT_ROOT / "src").rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(path.relative_to(PROJECT_ROOT).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


# --- Escenario 1: golden dataset ---------------------------------------------------
def test_bdd_s1_golden_dataset_de_10_casos_con_cobertura_completa() -> None:
    # Given el golden dataset de triaje del Hito 006
    cases = json.loads(DATASET_PATH.read_text(encoding="utf-8"))

    # When el equipo lo carga para evaluar
    records = load_triage_dataset()

    # Then contiene exactamente 10 casos con identificadores únicos
    assert len(cases) == len(records) == 10
    assert [case["case_id"] for case in cases] == [f"TRIAGE-{n:02d}" for n in range(1, 11)]
    assert len({case["inputs"]["incident_id"] for case in cases}) == 10
    for case in cases:
        # And cada caso tiene un reporte no vacío y la verdad de referencia completa
        assert set(case) == {"case_id", "source", "inputs", "expectations"}
        assert set(case["inputs"]) == set(INPUT_KEYS)
        assert all(isinstance(case["inputs"][key], str) and case["inputs"][key].strip() for key in INPUT_KEYS)
        expectations = case["expectations"]
        assert set(expectations) == {"severity", "recommended_team", "expected_agent_strategy", "notes"}
        assert expectations["severity"] in VALID_SEVERITIES
        assert expectations["recommended_team"] in VALID_TEAMS
        assert expectations["expected_agent_strategy"] == "langgraph_agent"
        assert expectations["notes"].strip()

    # And cubre las 4 severidades y los 4 equipos
    severities = Counter(case["expectations"]["severity"] for case in cases)
    teams = Counter(case["expectations"]["recommended_team"] for case in cases)
    assert set(severities) == set(VALID_SEVERITIES)
    assert set(teams) == set(VALID_TEAMS)

    # And incluye la trampa léxica "hoy mismo" y el caso de borde de Ingress
    by_id = {case["case_id"]: case for case in cases}
    assert "hoy mismo" in by_id["TRIAGE-02"]["inputs"]["raw_text"]
    assert (
        by_id["TRIAGE-02"]["expectations"]["severity"],
        by_id["TRIAGE-02"]["expectations"]["recommended_team"],
    ) == ("P2", "Security-IAM")
    assert "Ingress" in by_id["TRIAGE-10"]["inputs"]["raw_text"]
    assert (
        by_id["TRIAGE-10"]["expectations"]["severity"],
        by_id["TRIAGE-10"]["expectations"]["recommended_team"],
    ) == ("P1", "Platform-SRE")
    # And el IDOR no contiene "urgente" ni "502"
    idor = by_id["TRIAGE-06"]["inputs"]["raw_text"].lower()
    assert "company_id" in idor and "urgente" not in idor and "502" not in idor

    # And la carga entrega el formato que consume mlflow.genai.evaluate
    assert all(set(record) == {"inputs", "expectations"} for record in records)


def test_bdd_s1b_carga_rechaza_inputs_con_llaves_inesperadas(tmp_path: Path) -> None:
    # Given un caso cuyos inputs traen una llave adicional
    bad = [
        {
            "case_id": "TRIAGE-X",
            "inputs": {"incident_id": "INC-1", "raw_text": "x", "title": "t"},
            "expectations": {},
        }
    ]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    # When / Then la carga falla nombrando el caso
    with pytest.raises(ValueError, match="TRIAGE-X"):
        load_triage_dataset(path)


# --- Escenario 2: severidad y equipo exactos -----------------------------------------
EXPECTED_P0_BACKEND = {
    "severity": "P0",
    "recommended_team": "Backend-Core",
    "expected_agent_strategy": "langgraph_agent",
}


@pytest.mark.parametrize(
    ("outputs", "expected_severity", "expected_team"),
    [
        ({"severity": "P0", "recommended_team": "Backend-Core"}, "yes", "yes"),
        ({"severity": "P1", "recommended_team": "Platform-SRE"}, "no", "no"),
        ({"severity": "P0", "recommended_team": "Data-DBA"}, "yes", "no"),
        ({}, "no", "no"),
    ],
    ids=["acierto-total", "fallo-total", "solo-severidad", "salida-vacia"],
)
def test_bdd_s2_severity_y_team_exact_match(
    outputs: dict, expected_severity: str, expected_team: str
) -> None:
    # Given un caso cuya verdad de referencia es P0 para Backend-Core
    # When se califica la clasificación
    severity = severity_exact_match(outputs=outputs, expectations=EXPECTED_P0_BACKEND)
    team = team_exact_match(outputs=outputs, expectations=EXPECTED_P0_BACKEND)

    # Then cada métrica emite el veredicto esperado
    assert (severity.value, team.value) == (expected_severity, expected_team)
    # And un fallo muestra el valor obtenido y el esperado
    if outputs and severity.value == "no":
        assert "'P1'" in severity.rationale and "'P0'" in severity.rationale
    if outputs and team.value == "no":
        assert repr(outputs["recommended_team"]) in team.rationale and "'Backend-Core'" in team.rationale
    if not outputs:
        assert "no contiene" in severity.rationale and "no contiene" in team.rationale


# --- Escenario 3: contrato de dominio y estrategia -----------------------------------
@pytest.mark.parametrize(
    ("outputs", "expected", "reason_fragment"),
    [
        (
            {"severity": "P0", "recommended_team": "Backend-Core", "strategy": "langgraph_agent"},
            "yes",
            "válido",
        ),
        ({"severity": "P9", "recommended_team": "Backend-Core", "strategy": "langgraph_agent"}, "no", "'P9'"),
        (
            {"severity": "P1", "recommended_team": "Frontend-Team", "strategy": "langgraph_agent"},
            "no",
            "'Frontend-Team'",
        ),
        (
            {"severity": "P0", "recommended_team": "Backend-Core", "strategy": "heuristic_fallback"},
            "no",
            "Degradación silenciosa",
        ),
        (
            {"severity": "P0", "recommended_team": "Backend-Core", "strategy": "heuristic_baseline"},
            "no",
            "Baseline determinista",
        ),
        ({"severity": "P0", "recommended_team": "Backend-Core"}, "no", "None"),
    ],
    ids=[
        "agente-valido",
        "severidad-invalida",
        "equipo-invalido",
        "fallback-silencioso",
        "baseline",
        "sin-strategy",
    ],
)
def test_bdd_s3_domain_contract_and_strategy(outputs: dict, expected: str, reason_fragment: str) -> None:
    # Given que se espera la estrategia langgraph_agent
    # When se califica la clasificación
    feedback = domain_contract_and_strategy(outputs=outputs, expectations=EXPECTED_P0_BACKEND)
    # Then el veredicto y su motivo identifican la causa
    assert feedback.value == expected
    assert reason_fragment in feedback.rationale


# --- Escenario 4: juez LLM (solo construcción, sin red) -------------------------------
def test_bdd_s4_juez_triage_rationale_quality_respeta_gemini_judge_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given que no hay red ni GEMINI_API_KEY (conftest) ni GEMINI_JUDGE_MODEL
    monkeypatch.delenv("GEMINI_JUDGE_MODEL", raising=False)
    # When se construye el juez sin indicar modelo
    judge = build_triage_rationale_judge()
    # Then usa gemini:/gemini-2.5-flash
    assert judge.name == "triage_rationale_quality"
    assert judge.model == "gemini:/gemini-2.5-flash"

    # And given GEMINI_JUDGE_MODEL=gemini-2.5-pro, then usa gemini:/gemini-2.5-pro
    monkeypatch.setenv("GEMINI_JUDGE_MODEL", "gemini-2.5-pro")
    assert build_triage_rationale_judge().model == "gemini:/gemini-2.5-pro"
    # And un modelo explícito prevalece sobre la variable
    assert build_triage_rationale_judge(judge_model="gemini-2.5-flash-lite").model == (
        "gemini:/gemini-2.5-flash-lite"
    )
    # And las instrucciones solo usan el reporte y la clasificación, no la verdad de referencia
    assert "{{ inputs }}" in judge.instructions and "{{ outputs }}" in judge.instructions
    assert "{{ expectations }}" not in judge.instructions
    # And su media se registra como métrica (make_judge deja aggregations=[] con Literal yes/no)
    assert judge.aggregations == ["mean"]
    # And tolera modelos lentos más allá de los 300 s por defecto de MLflow
    assert judge.timeout == 900
    # And la rúbrica v2 incluye el enrutamiento oficial del dominio y los criterios C1–C5
    assert JUDGE_RUBRIC_VERSION == "v2"
    for component, team in COMPONENT_TEAM.items():
        assert f"{component} -> {team}" in judge.instructions
    assert all(f"C{n}." in judge.instructions for n in range(1, 6))
    # And la rúbrica v1 sigue disponible solo para recalibrar, y una versión desconocida se rechaza
    v1 = build_triage_rationale_judge(rubric_version="v1")
    assert "C1." not in v1.instructions and v1.aggregations == ["mean"]
    with pytest.raises(ValueError):
        build_triage_rationale_judge(rubric_version="v9")
    # And los ejemplos de calibración son sintéticos: ningún reporte del golden dataset aparece
    for record in load_triage_dataset():
        assert record["inputs"]["raw_text"][:60] not in judge.instructions


# --- Escenario 5: corridas comparativas en MLflow ------------------------------------
def test_bdd_s5_dos_corridas_nombradas_en_mlflow_sin_modificar_src(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Given un entorno de evaluación aislado (siembra falsa) y un servidor MLflow local temporal
    monkeypatch.setenv("GEMINI_API_KEY", "clave-de-prueba-offline")  # el LLM real nunca se crea
    monkeypatch.setenv("MLFLOW_DISABLE_AGENT_HINT", "1")
    tracking_uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    expectations = {r["inputs"]["incident_id"]: r["expectations"] for r in load_triage_dataset()}
    llm = GoldenStructuredLLM(expectations)
    classifiers = {
        BASELINE_RUN: RuleBasedTriageClassifier(strategy="heuristic_baseline"),
        AGENT_RUN: LangGraphTriageAgent(semantic_store=FakeSemanticStore(), structured_llm=llm),
    }
    prepared: List[int] = []

    def fake_prepare() -> List[str]:
        prepared.append(1)
        return ["INC-1001"]

    before = _src_fingerprint()

    # When se ejecuta la evaluación comparativa con --skip-judge
    metrics = run_triage_eval.run(
        skip_judge=True,
        tracking_uri=tracking_uri,
        classifiers=classifiers,
        prepare_environment=fake_prepare,
    )

    # Then el entorno se preparó una sola vez antes de las corridas
    assert prepared == [1]
    # And el experimento contiene exactamente las dos corridas nombradas
    mlflow.set_tracking_uri(tracking_uri)
    experiment = mlflow.get_experiment_by_name(EXPERIMENT_NAME)
    runs = mlflow.search_runs(experiment_ids=[experiment.experiment_id], output_format="list")
    assert sorted(run.info.run_name for run in runs) == sorted([BASELINE_RUN, AGENT_RUN])
    for run in runs:
        # And cada una registra las 3 métricas deterministas y sus parámetros
        assert set(DETERMINISTIC_METRICS) <= set(run.data.metrics)
        assert run.data.params["judge_enabled"] == "False"
        assert "judge_model" not in run.data.params
        # And evaluó los 10 casos, cada uno con predict_fn como raíz de su traza
        traces = mlflow.search_traces(run_id=run.info.run_id, return_type="list")
        roots = [next(span for span in t.data.spans if span.parent_id is None) for t in traces]
        assert {root.name for root in roots} == {"predict_fn"}
        assert {root.inputs["incident_id"] for root in roots} == set(expectations)

    # And el baseline nunca cumple la estrategia agéntica; el agente sí, sin degradar
    baseline, agent = metrics[BASELINE_RUN], metrics[AGENT_RUN]
    assert baseline["domain_contract_and_strategy/mean"] == 0.0
    assert baseline["severity_exact_match/mean"] == pytest.approx(0.6)
    assert baseline["team_exact_match/mean"] == pytest.approx(0.7)
    assert all(agent[key] == 1.0 for key in DETERMINISTIC_METRICS)
    assert llm.calls >= 10
    params = {run.info.run_name: run.data.params for run in runs}
    assert params[BASELINE_RUN]["strategy_label"] == "heuristic_baseline"
    assert params[AGENT_RUN]["classifier"] == "LangGraphTriageAgent"

    # And ningún archivo de src/ cambió
    assert _src_fingerprint() == before


@pytest.mark.parametrize(
    ("api_key", "eval_url"),
    [("", EVAL_URL), ("clave-de-prueba-offline", OPERATIONAL_URL)],
    ids=["sin-gemini-api-key", "apunta-a-la-bd-operativa"],
)
def test_bdd_s5b_entorno_invalido_termina_con_codigo_2_sin_corridas(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, api_key: str, eval_url: str
) -> None:
    # Given que falta GEMINI_API_KEY o EVAL_DATABASE_URL apunta a la base operativa
    monkeypatch.setenv("GEMINI_API_KEY", api_key)
    monkeypatch.setenv("EVAL_DATABASE_URL", eval_url)
    monkeypatch.setenv("DATABASE_URL", OPERATIONAL_URL)

    def must_not_run(**_kwargs):
        raise AssertionError("no debe crear corridas")

    monkeypatch.setattr(run_triage_eval, "run", must_not_run)
    # When se ejecuta con --skip-judge
    exit_code = run_triage_eval.main(["--skip-judge"])
    # Then termina con código 2 y un mensaje en stderr
    assert exit_code == 2
    assert capsys.readouterr().err.strip()


# --- Escenario 6: auditoría de calibración humano-vs-juez ----------------------------
def test_bdd_s6_matriz_de_confusion_y_kappa_de_cohen() -> None:
    # Given los veredictos de la auditoría v1 (humano 9 yes; juez 6 yes, 5 coincidentes)
    human = ["yes", "yes", "no", "yes", "yes", "yes", "yes", "yes", "yes", "yes"]
    judge = ["yes", "yes", "yes", "no", "yes", "yes", "yes", "no", "no", "no"]
    # When se construye la matriz 2×2
    report = confusion_matrix(human, judge)
    # Then TP=5, TN=0, FP=1, FN=4, acuerdo 50 %, p_e=0.58 y κ≈−0.19 (peor que el azar)
    assert (report.tp, report.tn, report.fp, report.fn) == (5, 0, 1, 4)
    assert report.agreement == pytest.approx(0.5)
    assert report.expected_agreement == pytest.approx(0.58)
    assert report.cohen_kappa == pytest.approx(-0.1905, abs=1e-3)
    # And un juez que siempre dice "yes" logra 90 % de acuerdo pero κ = 0
    always_yes = confusion_matrix(human, ["yes"] * 10)
    assert always_yes.agreement == pytest.approx(0.9) and always_yes.cohen_kappa == pytest.approx(0.0)
    # And el acuerdo perfecto vale κ = 1, incluso si ambos son constantes
    assert confusion_matrix(human, human).cohen_kappa == pytest.approx(1.0)
    assert confusion_matrix(["yes"] * 3, ["yes"] * 3).cohen_kappa == 1.0
    # And los veredictos inválidos se rechazan
    with pytest.raises(ValueError):
        confusion_matrix(["yes"], ["maybe"])


def test_bdd_s6b_set_de_calibracion_congela_las_salidas_auditadas() -> None:
    # Given el set de calibración con las salidas auditadas del agente
    cases = load_calibration_set()
    golden = {r["inputs"]["incident_id"]: r for r in load_triage_dataset()}
    # Then cubre los 10 casos golden con las mismas entradas
    assert [case["case_id"] for case in cases] == [f"TRIAGE-{n:02d}" for n in range(1, 11)]
    assert {case["inputs"]["incident_id"] for case in cases} == set(golden)
    for case in cases:
        assert case["inputs"] == golden[case["inputs"]["incident_id"]]["inputs"]
        # And cada salida respeta el contrato del dominio y la estrategia del agente
        outputs = case["outputs"]
        assert outputs["severity"] in VALID_SEVERITIES and outputs["recommended_team"] in VALID_TEAMS
        assert outputs["strategy"] == "langgraph_agent" and outputs["rationale"].strip()
        assert {case["human_verdict"], case["human_verdict_v1"], case["judge_v1_verdict"]} <= {"yes", "no"}
    # And reproduce la matriz de la auditoría v1
    v1 = confusion_matrix([c["human_verdict_v1"] for c in cases], [c["judge_v1_verdict"] for c in cases])
    assert (v1.tp, v1.tn, v1.fp, v1.fn) == (5, 0, 1, 4)


def test_bdd_s6c_calibracion_registra_metricas_en_mlflow_sin_red(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from mlflow.entities import Feedback
    from mlflow.genai import scorer

    from evals import calibrate_triage_judge

    # Given un juez determinista que coincide con el humano salvo en TRIAGE-03 (lo aprueba)
    humans = {c["inputs"]["incident_id"]: c["human_verdict"] for c in load_calibration_set()}

    @scorer
    def triage_rationale_quality(inputs, outputs):
        verdict = "yes" if inputs["incident_id"] == "INC-1003" else humans[inputs["incident_id"]]
        return Feedback(value=verdict, rationale="juez de prueba")

    tracking_uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    monkeypatch.setenv("MLFLOW_DISABLE_AGENT_HINT", "1")
    # When se ejecuta la calibración
    outcome = calibrate_triage_judge.run(tracking_uri=tracking_uri, judge=triage_rationale_quality)
    # Then la matriz refleja un único falso positivo
    report = outcome["report"]
    assert (report.fp, report.fn, report.tp + report.tn) == (1, 0, 9)
    assert outcome["judge_verdicts"]["TRIAGE-03"] == "yes"
    # And la corrida registra acuerdo, κ y la versión de la rúbrica
    mlflow.set_tracking_uri(tracking_uri)
    experiment = mlflow.get_experiment_by_name(calibrate_triage_judge.EXPERIMENT_NAME)
    [run] = mlflow.search_runs(experiment_ids=[experiment.experiment_id], output_format="list")
    assert run.info.run_name == f"triage_judge_calibration_{JUDGE_RUBRIC_VERSION}"
    assert run.data.metrics["human_judge_agreement"] == pytest.approx(0.9)
    assert run.data.metrics["cohen_kappa"] == pytest.approx(report.cohen_kappa)
    assert run.data.params["judge_rubric_version"] == JUDGE_RUBRIC_VERSION
    assert CALIBRATION_PATH.name == run.data.params["calibration_set"]


def test_bdd_s6d_calibracion_aborta_si_el_juez_no_emite_veredicto(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from mlflow.genai import scorer

    from evals import calibrate_triage_judge

    # Given un juez que falla en todos los casos (p. ej. cuota agotada)
    @scorer
    def triage_rationale_quality(inputs, outputs):
        raise RuntimeError("Quota exceeded")

    monkeypatch.setenv("MLFLOW_DISABLE_AGENT_HINT", "1")
    # When se ejecuta la calibración / Then se aborta sin calcular una matriz engañosa
    with pytest.raises(calibrate_triage_judge.JudgeUnavailableError, match="10/10"):
        calibrate_triage_judge.run(
            tracking_uri=f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}", judge=triage_rationale_quality
        )
