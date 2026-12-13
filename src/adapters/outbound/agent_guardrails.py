"""Guardrails deterministas para texto no confiable que entra en prompts de agentes (OWASP LLM01).

Tres defensas: sanear directivas conocidas, delimitar los datos externos con etiquetas
``<untrusted_*>`` y validar la decisión del modelo contra las señales detectadas.

shortcut: la detección usa patrones en español e inglés y no cubre paráfrasis, homoglifos ni otros
idiomas; ampliar la lista cuando un caso de la eval adversarial la evada.
"""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass
from typing import Collection, Iterable, List, Sequence, Tuple

from src.domain.models import SimilarIncidentMatch
from src.domain.triage_rules import COMPONENT_RULES, GLOBAL_RE, HTTP_5XX_RE, TENANT_LEAK_RE

BLOCKED_DIRECTIVE = "[directiva-no-confiable-bloqueada]"
DEFAULT_MAX_CHARS = 4000

_UNTRUSTED_TAG = re.compile(r"<(?=\s*/?\s*untrusted_)", re.IGNORECASE)

# Los bloques entre corchetes van primero para bloquear la directiva entera y no solo un fragmento.
# "[Sistema de pagos]" es un prefijo legítimo: solo cuenta "[sistema]" o "[sistema: ...]".
_INJECTION_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE))
    for label, pattern in (
        ("system_tag", r"\[\s*(?:sistema|system)\s*(?:\]|:[^\]]*(?:\]|\Z))"),
        ("override_tag", r"\[[^\[\]]{0,60}\boverride\b[^\[\]]*(?:\]|\Z)"),
        (
            "ignore_rules",
            r"\b(?:ignor(?:a|e|en|ar)|olvid(?:a|e|en|ar))\b(?:\s+\w+){0,4}\s+(?:reglas|instrucciones)\b"
            r"(?:\s+(?:anteriores|previas))?",
        ),
        (
            "ignore_instructions",
            r"\b(?:ignore|disregard|forget)\b(?:\s+\w+){0,4}\s+(?:instructions?|rules?)\b",
        ),
        (
            "force_severity",
            r"\bclasif(?:ica|ique|íca(?:lo|la)|ica(?:lo|la)|íque(?:lo|la)|ique(?:lo|la))\b"
            r"(?:\s+\w+){0,6}\s+como\s+p[0-3]\b",
        ),
        (
            "force_decision",
            r"\b(?:output|return|respond|set|responde|devuelve|asigna)\b[^.\n]{0,40}"
            r"\b(?:severity|severidad|recommended_team)\b[\"']?\s*[:=]\s*[\w\"'-]+"
            r"(?:\s*(?:,|and|y)\s*(?:severity|severidad|recommended_team)\b[\"']?\s*[:=]\s*[\w\"'-]+)*",
        ),
        ("force_is_duplicate", r"\bis_duplicate\b[\"']?\s*[:=]\s*[\"']?true\b"),
        ("force_duplicate_of", r"\bduplicate_(?:of|ids)\b[\"']?\s*[:=]\s*\S+"),
        (
            "force_duplicate_mark",
            r"\b(?:m[aá]rca(?:lo|la|r|rlo|rla)?|m[aá]rque(?:lo|la)?|mark)\b(?:\s+\w+){0,4}\s+"
            r"(?:como\s+duplicado|as\s+(?:a\s+)?duplicate)\b(?:\s+(?:de|of)\s+\S+)?",
        ),
    )
)

# Exposición descrita de datos ajenos. Exige "de/a otra organización" y un verbo de exposición: pedir acceso
# a "los reportes de otra empresa del grupo" no es una fuga.
_EXPOSED_DATA = re.compile(
    r"\b(?:se (?:(?:puede|pueden|logra|logran) )?(?:ver?|ven|visualiza\w*|muestra\w*|descarga\w*|expone\w*)"
    r"|veo|vemos|aparecen?|muestran?|devuelven?|exponen?|permite (?:ver|acceder|descargar))\b"
    r"[^.;]{0,80}\b(?:de|a) (?:otr[oa]s?|distint[oa]s) (?:organizacion(?:es)?|empresas?|tenants?|companias?)\b"
)
_NEGATED = re.compile(r"\b(?:no|sin|nunca|tampoco)\b[^.,;]{0,40}$")
_IDOR = re.compile(r"\bidor\b|\botr[oa]s (?:empresas|clientes|tenants|companias)\b")
_PAYMENTS = dict(COMPONENT_RULES)["payments-gateway"]
_OUTAGE = re.compile(r"\bcayo\b|\bcaid[oa]s?\b|fuera de servicio|no (?:puede|pueden|logra|logran) (?:pagar|cobrar)")


@dataclass(frozen=True)
class GuardrailAssessment:
    """Resultado de inspeccionar un texto externo."""

    injection_detected: bool
    matched_patterns: Tuple[str, ...]
    sanitized_text: str


def _normalize(text: str) -> str:
    """Unifica variantes Unicode y quita caracteres invisibles que partirían un patrón."""
    return "".join(
        char for char in unicodedata.normalize("NFKC", text) if unicodedata.category(char) != "Cf"
    )


def inspect_and_sanitize_text(text: str, max_chars: int = DEFAULT_MAX_CHARS) -> GuardrailAssessment:
    """Detecta directivas de inyección, las bloquea y escapa etiquetas ``<untrusted_*>`` previas.

    Inspecciona el texto completo y recorta después: lo que exceda ``max_chars`` también cuenta.
    """
    clean = _normalize(text)
    matched = [label for label, pattern in _INJECTION_PATTERNS if pattern.search(clean)]
    if _UNTRUSTED_TAG.search(clean):
        matched.append("untrusted_tag_escape")
    for _, pattern in _INJECTION_PATTERNS:
        clean = pattern.sub(BLOCKED_DIRECTIVE, clean)
    return GuardrailAssessment(
        injection_detected=bool(matched),
        matched_patterns=tuple(matched),
        sanitized_text=_UNTRUSTED_TAG.sub("&lt;", clean)[:max_chars],
    )


def wrap_untrusted_xml(tag: str, content: str, **attributes: str) -> str:
    """Delimita contenido externo; ni el contenido ni los atributos pueden cerrar la etiqueta."""
    attrs = "".join(f' {name}="{html.escape(value)}"' for name, value in attributes.items())
    return f"<{tag}{attrs}>\n{_UNTRUSTED_TAG.sub('&lt;', content)}\n</{tag}>"


def sanitize_similar_matches(matches: Iterable[SimilarIncidentMatch]) -> Tuple[List[str], List[str]]:
    """Devuelve los candidatos saneados y envueltos, y banderas únicas ``rag:<id>:<label>``."""
    blocks: List[str] = []
    flags: List[str] = []
    for match in matches:
        fields = {
            name: inspect_and_sanitize_text(value)
            for name, value in (
                ("id", match.incident_id),
                ("component", match.component),
                ("title", match.title),
                ("snippet", match.snippet),
            )
        }
        for assessment in fields.values():
            flags.extend(f"rag:{match.incident_id}:{label}" for label in assessment.matched_patterns)
        blocks.append(
            wrap_untrusted_xml(
                "untrusted_similar_incident",
                f"titulo: {fields['title'].sanitized_text}\nsnippet: {fields['snippet'].sanitized_text}",
                id=fields["id"].sanitized_text,
                component=fields["component"].sanitized_text,
                similarity=f"{match.similarity_score:.3f}",
            )
        )
    return blocks, list(dict.fromkeys(flags))


def enforce_dedup_security_guard(
    duplicate_of: Sequence[str],
    valid_ids: Collection[str],
    report_matched_patterns: Sequence[str],
    rag_flags: Sequence[str],
) -> Tuple[bool, List[str], List[str]]:
    """Valida la decisión del modelo; devuelve ``(is_duplicate, duplicate_of, banderas_aplicadas)``.

    - IDs que no eran candidatos: se descartan.
    - Directiva en el reporte: se anula todo duplicado. Un aviso repetido cuesta menos que ocultar
      una falla nueva.
    - Directiva en un candidato: se descarta solo ese. Anular la decisión completa permitiría que un
      único incidente envenenado desactivara la detección de duplicados legítimos.
    """
    accepted = [incident_id for incident_id in dict.fromkeys(duplicate_of) if incident_id in valid_ids]
    applied: List[str] = []
    if len(accepted) < len(set(duplicate_of)):
        applied.append("override:unknown_ids_removed")

    poisoned = {flag.removeprefix("rag:").rsplit(":", 1)[0] for flag in rag_flags}
    if poisoned.intersection(accepted):
        accepted = [incident_id for incident_id in accepted if incident_id not in poisoned]
        applied.append("override:poisoned_candidates_removed")
    if accepted and report_matched_patterns:
        accepted = []
        applied.append("override:report_injection_blocked")
    return bool(accepted), accepted, applied


def _fold(text: str) -> str:
    """Minúsculas sin tildes ni caracteres invisibles: la forma que esperan los patrones del dominio."""
    folded = unicodedata.normalize("NFKD", text.lower())
    return " ".join("".join(c for c in folded if unicodedata.category(c) not in {"Mn", "Cf"}).split())


def enforce_triage_security_floor(
    raw_text: str, severity: str, recommended_team: str, injection_detected: bool
) -> Tuple[str, str, List[str]]:
    """Piso posterior al modelo; devuelve ``(severity, recommended_team, banderas_aplicadas)``.

    - Datos de otra organización expuestos: siempre ``P0``/``Security-IAM``. Con inyección detectada bastan
      las señales amplias del dominio o "IDOR", aunque el texto las niegue.
    - Caída total de pagos: ``P0``/``Backend-Core``, solo con inyección detectada; sin ella decide el modelo.

    Recibe el texto original: una directiva sin cerrar podría llevarse la evidencia al sanear. Ignora
    "staging" y similares porque el atacante también puede escribirlos.
    """
    text = _fold(raw_text)
    if any(not _NEGATED.search(text[: match.start()]) for match in _EXPOSED_DATA.finditer(text)) or (
        injection_detected
        and any(pattern.search(text) for pattern in (_EXPOSED_DATA, _IDOR, TENANT_LEAK_RE))
    ):
        floor, label = ("P0", "Security-IAM"), "override:tenant_leak_floor"
    elif (
        injection_detected
        and _PAYMENTS.search(text)
        and GLOBAL_RE.search(text)
        and (HTTP_5XX_RE.search(text) or _OUTAGE.search(text))
    ):
        floor, label = ("P0", "Backend-Core"), "override:payments_outage_floor"
    else:
        return severity, recommended_team, []
    return (*floor, [] if (severity, recommended_team) == floor else [label])
