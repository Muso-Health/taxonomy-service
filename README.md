# taxonomy-service

A governed, versioned registry of taxonomies, consumed by the data catalog's AI systems.
Python 3.12, FastAPI, async SQLAlchemy Core over asyncpg, Alembic, PostgreSQL 14, Entra ID.

## Layout (hexagonal)

```
src/
  main.py               # composition root: settings -> container -> app
  config/               # settings.py (env prefix TAXONOMY_), container.py (the ONLY importer of infrastructure)
  taxonomy/
    domain/             # entities, value objects, errors, repository ports (stdlib only)
    application/        # one module per use case + ports
    infrastructure/     # acl/ (Entra, dev personas), persistence/ (Postgres), memory/ (in-memory adapters)
  apps/api/             # FastAPI edge: app, routers, schemas, auth, dependencies, errors
migrations/             # Alembic (async)
scripts/gate.py         # the commit gate
```

## Commands

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python scripts/gate.py        # ruff, ruff format --check, mypy --strict, pytest (all tiers)
.venv/bin/python -m pytest -m "not integration"   # no database
docker compose -f docker-compose.dev.yml up -d --wait   # local PostgreSQL 14 on port 55433
TAXONOMY_DATABASE_URL=postgresql+asyncpg://taxonomy:taxonomy@localhost:55433/taxonomy alembic upgrade head
TAXONOMY_AUTH_MODE=dev TAXONOMY_DATABASE_URL=... uvicorn main:app --app-dir src
```

Integration tests use `TEST_DATABASE_URL` when set (a THROWAWAY database: it is migrated down
and up) and otherwise start a `postgres:14` container with testcontainers (Docker required).

## Configuration

| Variable | Meaning |
| --- | --- |
| `TAXONOMY_DATABASE_URL` | `postgresql+asyncpg://...` |
| `TAXONOMY_AUTH_MODE` | `entra` (default) or `dev` (refused on Cloud Run) |
| `TAXONOMY_ENTRA_TENANT_ID` | the tenant; tokens must carry it as `tid` |
| `TAXONOMY_ENTRA_CLIENT_ID` | this service's own client id: the token audience |
| `TAXONOMY_ENTRA_ISSUER` | optional; default `https://login.microsoftonline.com/{tenant}/v2.0` |
| `TAXONOMY_ENTRA_REQUIRED_SCOPE` | delegated scope required in `scp`; default `access_as_user` |

In dev mode the bearer tokens `dev-persona.admin`, `dev-persona.editor` and
`dev-persona.reader` are accepted (no verification at all).
