"""Contrato de la API (IO-06): el esquema publicado es el que sirve la aplicación."""

import json
from pathlib import Path

CONTRACT = Path(__file__).resolve().parent.parent / "docs" / "api" / "openapi.json"


def test_versioned_openapi_matches_the_application(client) -> None:
    versioned = json.loads(CONTRACT.read_text(encoding="utf-8"))
    assert client.app.openapi() == versioned, "El contrato cambió: corre `just openapi` y explícalo en el PR."
