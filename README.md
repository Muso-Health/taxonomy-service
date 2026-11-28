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

## API

Every route but `/health` needs a valid bearer token (401 otherwise). Errors: 404 unknown
taxonomy/version/term (or no active version), 409 conflicts (writing to a non-draft version,
a second open version, a used slug or term code), 422 invalid input.

| Route | |
| --- | --- |
| `GET /health` | status and version |
| `GET /me` | the caller (Entra oid) |
| `GET /taxonomies?country=&slug=` | list; `country` includes every-country taxonomies |
| `POST /taxonomies` | create, with its draft version 1 |
| `GET /taxonomies/{id}` | metadata |
| `GET /taxonomies/{id}/versions` | versions and their status |
| `GET /taxonomies/{id}/versions/{version}` | the version's term tree |
| `GET /taxonomies/{id}/active` | the active version's term tree |
| `POST /taxonomies/{id}/drafts` | open the next draft, optionally `copy_from_version` |
| `POST /taxonomies/{id}/versions/{version}/terms` | add a term to a draft |
| `PATCH /taxonomies/{id}/versions/{version}/terms/{term_id}` | edit code, position, parent, fields |
| `DELETE /taxonomies/{id}/versions/{version}/terms/{term_id}` | remove a term and its subtree |
