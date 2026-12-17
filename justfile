# `just check` corre en local lo mismo que las etapas 1-6 de ci-standard (hygiene → regression).
# Cada línea es un comando simple, válido en PowerShell y en sh.
set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]

# La versión de Python del Dockerfile y del CI.
export UV_PYTHON := "3.12"

standard := "https://raw.githubusercontent.com/jdcarranzas/ci-standard/v1/scripts"
gitleaks := "zricethezav/gitleaks:v8.30.1"

# Todas las verificaciones (requiere Docker)
check: hygiene format lint types test regression

# Secretos en el historial, archivos > 5 MB y secciones del README
hygiene:
    docker run --rm -v "{{ justfile_directory() }}:/repo" {{ gitleaks }} git --redact --no-banner /repo
    uv run --no-project {{ standard }}/check_large_files.py .
    uv run --no-project {{ standard }}/check_readme.py .

format:
    uv run ruff format --check .

lint: security
    uv run ruff check .

types:
    uv run pyright

# Regenera docs/api/openapi.json; explica el cambio en el PR
openapi:
    uv run python -m scripts.export_openapi

# Offline; cobertura mínima de 80 % en domain + application ([tool.coverage.run])
test:
    uv run pytest --cov --cov-report=term-missing --cov-fail-under=80

# En CI llega por `regression`: el gate lint del estándar solo corre `ruff check .`
[private]
security:
    uv run ruff check --select S src/

# Seguridad estática, docker-compose.yml válido, PostgreSQL real y evals deterministas; escribe metrics.extra.json
regression: security
    docker compose --profile eval config -q
    uv run python -m evals.run_regression
