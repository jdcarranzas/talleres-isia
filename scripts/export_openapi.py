"""Regenera docs/api/openapi.json (``just openapi``); tests/test_openapi_contract.py falla si difiere."""

import json
from pathlib import Path

from src.adapters.inbound.api.app import create_app
from src.application.services import IncidentService

TARGET = Path(__file__).resolve().parent.parent / "docs" / "api" / "openapi.json"

if __name__ == "__main__":
    schema = create_app(IncidentService()).openapi()
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(json.dumps(schema, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(TARGET)
