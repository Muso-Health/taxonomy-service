# taxonomy-service

A governed, versioned registry of taxonomies, prompts, own instructions (entity
dictionaries) and analysis profiles (what the semantic analyser runs with), consumed by the
data catalog's AI systems.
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
| `TAXONOMY_MEMBERSHIP_PROVIDER` | `catalog` or `dev` (refused on Cloud Run); default: `dev` in dev auth mode, else `catalog` |
| `TAXONOMY_CATALOG_URL` | the data catalog API's base URL (catalog provider) |
| `TAXONOMY_CATALOG_SERVICE_KEY` | the catalog service account's key, sent as `X-API-Key` (secret) |
| `TAXONOMY_CATALOG_TIMEOUT_SECONDS` | per coverage call; default 5 |
| `TAXONOMY_SERVICE_READ_KEY` | the read key backend consumers send as `X-Api-Key` on `/service` (secret; no default: unset, every `/service` read is 401) |
| `TAXONOMY_CORS_ALLOWED_ORIGINS` | browser origins allowed by CORS, comma-separated exact `scheme://host[:port]` (e.g. the catalog front); `GET POST PATCH DELETE` with `Authorization` and `Content-Type`, no credentials; empty (default): no CORS |

In dev mode the bearer tokens `dev-persona.admin`, `dev-persona.editor` and
`dev-persona.reader` are accepted (no verification at all).

## API

Every route but `/health` and `/service/...` needs a valid bearer token (401 otherwise). Errors: 403 not
covering the content owner team, 404 unknown
taxonomy/version/term (or no active version), 409 conflicts (writing to a non-draft version,
a second open version, a used slug, a term code already used by a sibling), 422 invalid
input. A taxonomy's `slug` is its stable handle across environments (its id differs per
environment): required at creation, unique, and never changed afterwards (`PATCH` refuses it,
422). A term code is unique among its siblings (the terms with the same parent, the roots
included): one code may appear under different parents.

Editing is for the content owner team: creating a taxonomy (the team and countries it
assigns), opening a draft and every term change (add, edit, move, delete) need the caller to
cover the taxonomy's `content_owner_team_id` for its countries, the same membership check as submitting and signing, asked first (403 otherwise,
nothing changed; a membership failure is 503/502 as for signing). Reads are not gated.

| Route | |
| --- | --- |
| `GET /health` | status and version |
| `GET /me` | the caller (Entra oid) |
| `GET /taxonomies?country=&slug=` | list, each with `active_version` (its number) and `versions` (every version and its status); `country` includes every-country taxonomies |
| `POST /taxonomies` | create, with its draft version 1 and its required `slug`; the caller must cover the team for the countries assigned (403 otherwise) |
| `GET /taxonomies/{id}` | metadata, and `can_edit`: whether the caller may open drafts and edit terms (the same coverage check; not on the list) |
| `GET /taxonomies/{id}/versions` | versions and their status |
| `GET /taxonomies/{id}/versions/{version}` | the version's nested term tree, any status (draft and in validation included) |
| `GET /taxonomies/{id}/active` | the active version's term tree |
| `POST /taxonomies/{id}/drafts` | open the next draft, a deep copy (new term ids, same codes, fields, positions) of the active version or of `copy_from_version`; returns it with its tree. 409 while a version is open, with `open_version` `{version, status}` naming it; 404 when nothing is active and no version is named |
| `POST /taxonomies/{id}/versions/{version}/terms` | add a term to a draft |
| `PATCH /taxonomies/{id}/versions/{version}/terms/{term_id}` | edit fields, position, parent; the code is immutable (a different `code` is 422) |
| `DELETE /taxonomies/{id}/versions/{version}/terms/{term_id}` | remove a term and its subtree |
| `PATCH /taxonomies/{id}` | change metadata, never the slug; team and countries frozen while a version is in validation |
| `POST /taxonomies/{id}/versions/{version}/submit` | open the validation; the author auto-signs when covering |
| `POST /taxonomies/{id}/versions/{version}/signatures` | the caller signs the open stage |
| `GET /taxonomies/{id}/versions/{version}/validation` | stage, snapshots, signatures (`signer_oid`, `signer_display_name`, `signed_at`), status |
| `POST /taxonomies/{id}/active` | `{"version": n}` promote/roll back; `null` clears |
| `POST /taxonomies/{id}/versions/{version}/deprecate` | deprecate a validated, non-active version |

**Prompts.** A global prompt (no countries, no term tree), identified by its `key`, has versions
under the same lifecycle as a taxonomy's. A version's `body` is a text template, kept exactly as
sent: not blank; `{taxonomy}` is optional and, if present, appears exactly once; no other `{` or
`}` (422 otherwise, checked when created, edited and submitted). A consumer that needs
`{taxonomy}` checks it itself. Every write, and signing, needs the caller to cover the content owner team for every
country (membership asked with no country). One signature validates: a covering author signs at
submit. A validated version refuses edits, submission and signatures (409).

| Route | |
| --- | --- |
| `GET /prompts/{key}` | metadata, `can_edit`, `active_version` and `versions` (every version with its body) |
| `POST /prompts` | create, with its draft version 1; without `body`, it is written later |
| `POST /prompts/{key}/drafts` | open the next draft, with the body of the active version or of `copy_from_version` |
| `PATCH /prompts/{key}/versions/{version}` | `{"body": ...}`: edit a draft's body |
| `POST /prompts/{key}/versions/{version}/submit` | open the validation; the author auto-signs when covering |
| `POST /prompts/{key}/versions/{version}/signatures` | the caller signs the open stage |
| `GET /prompts/{key}/versions/{version}/validation` | stage, snapshots, signatures (`signer_oid`, `signer_display_name`, `signed_at`), status; 404 if never submitted |
| `POST /prompts/{key}/active` | `{"version": n}` promote/roll back; `null` clears |
| `POST /prompts/{key}/versions/{version}/deprecate` | deprecate a validated, non-active version |

**Own instructions.** Global own instructions (an entity dictionary; no countries, no term
tree), identified by their `key`, mirror the prompt exactly: the same lifecycle, governance,
coverage (the content owner team for every country), one required signature (not settable over
the API) and author auto-sign at submit. A version's `body` is kept exactly as sent and is a
dictionary, one `label: term; term` per line: blank lines are skipped; every other line has a
colon (the first one splits it); the label before it, trimmed, is not empty and appears on no
other line (compared exactly, case included); the terms after it are split on `;` and trimmed,
and at least one is not empty (empty ones, as after a trailing `;`, are ignored). A draft may
be opened without its body (then empty), but a body given or edited is a valid dictionary, and
it is checked again at submit (422 otherwise, naming the line).

| Route | |
| --- | --- |
| `GET /own-instructions/{key}` | metadata, `can_edit`, `active_version` and `versions` (every version with its body) |
| `POST /own-instructions` | create, with its draft version 1; without `body`, it is written later |
| `POST /own-instructions/{key}/drafts` | open the next draft, with the body of the active version or of `copy_from_version` |
| `PATCH /own-instructions/{key}/versions/{version}` | `{"body": ...}`: edit a draft's body |
| `POST /own-instructions/{key}/versions/{version}/submit` | open the validation; the author auto-signs when covering |
| `POST /own-instructions/{key}/versions/{version}/signatures` | the caller signs the open stage |
| `GET /own-instructions/{key}/versions/{version}/validation` | stage, snapshots, signatures (`signer_oid`, `signer_display_name`, `signed_at`), status; 404 if never submitted |
| `POST /own-instructions/{key}/active` | `{"version": n}` promote/roll back; `null` clears |
| `POST /own-instructions/{key}/versions/{version}/deprecate` | deprecate a validated, non-active version |

**Analysis profiles.** A global analysis profile, identified by its `key`, is what the
semantic analyser runs with. A version's content is three references, located in this
environment by stable handles: `{taxonomy_slug, taxonomy_version, prompt_key, prompt_version,
own_instructions_key, own_instructions_version}` (slugs, and versions 1 or more: 422
otherwise). The lifecycle, governance, coverage (the content owner team for every country),
one required signature (not settable) and author auto-sign mirror own instructions; a draft
may be opened without its references (then null). At submit, and again at each signature,
every reference must resolve to an existing, validated version (a deprecated one still
counts) and the prompt must hold `{taxonomy}` exactly once: otherwise 409, naming the
reference, and nothing is written. The signature that validates stores the version's
`digest`: the sha256 hex of a canonical JSON of the resolved content, `{"taxonomy": terms,
"prompt": body, "own_instructions": body}`, where a term is `{code, fields: [{key, lang,
value}] as stored, children}` in (position, code) order. Names, slugs, countries, ids,
version numbers and raw position numbers are left out, so the same content has the same
digest in every environment. The digest is null until validated.

| Route | |
| --- | --- |
| `GET /analysis-profiles/{key}` | metadata, `can_edit`, `active_version` and `versions` (every version with its `references` and `digest`) |
| `POST /analysis-profiles` | create, with its draft version 1; without `references`, they are set later |
| `POST /analysis-profiles/{key}/drafts` | open the next draft, with the references of the active version or of `copy_from_version` |
| `PATCH /analysis-profiles/{key}/versions/{version}` | `{"references": {...}}`: set a draft's references |
| `POST /analysis-profiles/{key}/versions/{version}/submit` | check the references and open the validation; the author auto-signs when covering, which validates and stores the digest |
| `POST /analysis-profiles/{key}/versions/{version}/signatures` | the caller signs the open stage; the validating signature stores the digest |
| `GET /analysis-profiles/{key}/versions/{version}/validation` | stage, snapshots, signatures, status and `digest`; 404 if never submitted |
| `POST /analysis-profiles/{key}/active` | `{"version": n}` promote/roll back; `null` clears |
| `POST /analysis-profiles/{key}/versions/{version}/deprecate` | deprecate a validated, non-active version |

**Service reads (machine to machine).** Backend consumers (the semantic analyser, the
feedback expert) read with the `X-Api-Key` read key (`TAXONOMY_SERVICE_READ_KEY`), never an
Entra token; the key opens no other route, and a token opens no `/service` route. 401 without
the right key (before anything is looked up), 404 for an unknown taxonomy (id or slug),
prompt, own instructions, analysis profile or version, or no active version.

| Route | |
| --- | --- |
| `GET /service/taxonomies/{id}/active` | the active version |
| `GET /service/taxonomies/{id}/versions/{version}` | a validated version by number (a draft or a version in validation is 404, like a missing one) |
| `GET /service/taxonomies/by-slug/{slug}/active` | the active version, the taxonomy found by its slug (the same in every environment) |
| `GET /service/taxonomies/by-slug/{slug}/versions/{version}` | a validated version by number, the taxonomy found by its slug |
| `GET /service/prompts/{key}/active` | the prompt's active version |
| `GET /service/prompts/{key}/versions/{version}` | a validated version by number, deprecated or not (any other is 404, like a missing one) |
| `GET /service/own-instructions/{key}/active` | the own instructions' active version |
| `GET /service/own-instructions/{key}/versions/{version}` | a validated version by number, deprecated or not (any other is 404, like a missing one) |
| `GET /service/analysis-profiles/{key}/active` | the profile's active version, its pieces resolved |
| `GET /service/analysis-profiles/{key}/versions/{version}` | a validated version by number, deprecated or not (any other is 404, like a missing one) |

The prompt and own instructions reads answer `{key, version, status, body}`, `version` the
number of the version served and `body` the template or dictionary exactly as stored. The taxonomy reads answer `{taxonomy_id, slug, name, countries, version, status, terms}`, `terms` the root
terms in order, each `{code, position, fields: [{key, lang, value}], children: [...]}`
(`lang` null when the field has none; fields exactly as stored). The analysis profile reads
answer `{key, version, status, digest, taxonomy: {slug, version, terms}, prompt: {key,
version, body}, own_instructions: {key, version, body}}`: the digest and everything the
profile runs with, in one call (`terms` as in the taxonomy reads, bodies exactly as stored).

Governance (PATCH, submit, sign, active, deprecate) needs the caller to cover the content owner
team for the taxonomy's countries, asked of the `Membership` port (403 otherwise; signing is
checked against the stage's snapshot). The `catalog` provider asks
`GET {catalog}/service/teams/{team}/coverage?oid=..&country=..` on every check (no cache); the
`dev` provider lets `admin` and `editor` cover every team. A team unknown to the catalog is 409,
a refused service key or broken answer 502, a catalog timeout or 5xx 503: never a silent 403.

Each signature keeps the signer's display name from their validated token when signing (the
`name` claim, else `preferred_username`, else null), for display only: the oid stays the
identity. The author's name is captured by the same rule when the draft is opened (`POST
/taxonomies` for version 1, `POST /taxonomies/{id}/drafts` after), kept on the version
(`author_display_name`), and given to the author's automatic signature at submit, whoever
submits. Signatures recorded before migration 0005, and versions stored before 0006, have a
null name.

Migration 0009 gives every taxonomy without a slug one derived from its name (lower-cased,
whitespace runs joined by hyphens), then makes the slug required. A name that gives no valid
slug (an accent, a `/`...) or a slug already taken fails the migration, naming each taxonomy,
and changes nothing: set those slugs by hand (`PATCH` before 0009 still allowed it), then
migrate again.

## Deployment (Cloud Run + Cloud SQL)

One image (`Dockerfile`): the API by default (uvicorn on `$PORT`, 8080, probe `GET /health`),
`python -m migrate` (`alembic upgrade head`) and `python -m seed <file>` (a seed taxonomy,
see below) as Cloud Run jobs. On Cloud Run the
database is reached through the Cloud SQL Python Connector:

| Variable | Meaning |
| --- | --- |
| `TAXONOMY_CLOUDSQL_INSTANCE` | `project:region:instance`; when set, `TAXONOMY_DATABASE_URL` is ignored |
| `TAXONOMY_DB_NAME`, `TAXONOMY_DB_USER` | the database and its user |
| `TAXONOMY_DB_PASSWORD` | the user's password (secret) |
| `TAXONOMY_DB_IP_TYPE` | `public` (default), `private` or `psc` |

Local development is unchanged (`TAXONOMY_DATABASE_URL`, docker-compose).

`scripts/deploy/{provision,build,deploy,smoke,seed,circuit}.sh <env>` read
`scripts/deploy/config/<env>.env` (names and identifiers only, never a secret value).
`DRY_RUN=1` prints every command and runs none.

### Making it work in test

**Manual prerequisites (once, outside these scripts)**

1. **An Entra app registration for THIS service** (not the catalog's), in the Muso tenant
   `54f70170-aa34-45ae-8315-0fa0d17d916e`: expose an API with the delegated scope
   `access_as_user`, and set `"requestedAccessTokenVersion": 2` in its manifest (the service
   accepts v2 tokens only, audience = its client id). Client applications calling the
   service request that scope.
2. **The Cloud SQL (PostgreSQL 14) instance** exists: `musohealth:us-central1:test`, the one
   the data catalog uses (confirm `SQL_INSTANCE` in `config/test.env`).
3. **The data catalog (test)** is deployed with its migration **0061**
   (`READ_TEAM_MEMBERSHIP`), and in the catalog a **service account for the taxonomy
   service** holds the capability **READ_TEAM_MEMBERSHIP**; keep its **key** at hand (it is
   shown once, when created).
4. You are logged in with `gcloud auth login` on project `musohealth`, with rights to
   create service accounts, IAM bindings, Cloud SQL databases and users, secrets, Cloud Build
   builds and Cloud Run services and jobs.

**Configuration** — in `scripts/deploy/config/test.env`, set what is marked
`OPERATOR MUST SET`: **`ENTRA_CLIENT_ID`** (the app registration's client id). Check what is
marked `OPERATOR: confirm` (`SQL_INSTANCE`). `CATALOG_URL` may stay empty: deploy looks up
the URL of the Cloud Run service `data-catalog-engine-test`. Commit the change (build
refuses a dirty tree).

**Steps, in order**

1. `scripts/deploy/provision.sh test` — Artifact Registry repository `taxonomy-service`,
   runtime account `taxonomy-service-test-run@musohealth.iam.gserviceaccount.com`
   (`roles/cloudsql.client` on the project, `roles/secretmanager.secretAccessor` on its three
   secrets only), database `taxonomy_test` and user `taxonomy_test` (no password yet) on the
   existing instance, and the three secrets, **empty**. Idempotent.
2. **Set the secret values, in your own shell** (the scripts never do; nothing is echoed,
   nothing lands on disk or in the repository). Exactly three values, each as version **1**
   (the versions `config/test.env` pins):
   - **`taxonomy-service-test-db-password`**: the password of the database user
     `taxonomy_test`. Choose one, set it on the user, and store the same value:

     ```bash
     read -rsp 'New password for taxonomy_test: ' DB_PASSWORD; echo
     gcloud sql users set-password taxonomy_test --instance=test --project=musohealth \
       --prompt-for-password            # paste the same password
     printf '%s' "$DB_PASSWORD" | gcloud secrets versions add \
       taxonomy-service-test-db-password --data-file=- --project=musohealth
     unset DB_PASSWORD
     ```

   - **`taxonomy-service-test-catalog-service-key`**: the key of the catalog service account
     (prerequisite 3), sent as `X-API-Key`:

     ```bash
     read -rsp 'Catalog service-account key: ' CATALOG_KEY; echo
     printf '%s' "$CATALOG_KEY" | gcloud secrets versions add \
       taxonomy-service-test-catalog-service-key --data-file=- --project=musohealth
     unset CATALOG_KEY
     ```

   - **`taxonomy-service-test-read-key`**: the read key of the backend consumers
     (`X-Api-Key` on `/service`). Generate it straight into the secret, then hand it to the
     consumers' operators over a secure channel (`gcloud secrets versions access 1
     --secret=taxonomy-service-test-read-key --project=musohealth`):

     ```bash
     openssl rand -base64 32 | tr -d '\n' | gcloud secrets versions add \
       taxonomy-service-test-read-key --data-file=- --project=musohealth
     ```

3. `scripts/deploy/build.sh test` — Cloud Build builds and pushes
   `us-central1-docker.pkg.dev/musohealth/taxonomy-service/taxonomy-service:<commit>`.
4. `scripts/deploy/deploy.sh test` — runs the migration job `taxonomy-service-test-migrate`
   and waits for it, then deploys `taxonomy-service-test` (Cloud SQL attached, settings from an
   env-vars file, the three secrets as pinned references, `/health` startup and liveness
   probes) and routes 100% of the traffic to the new revision.
5. `scripts/deploy/smoke.sh test` — `/health` must be 200, an anonymous write 401 and a
   `/service` read without the key 401; prints
   the endpoint, the catalog URL and the secrets referenced (names and versions only).

   Steps 3 to 5 in one command: `scripts/deploy/release.sh test` runs `build.sh`,
   `deploy.sh` and `smoke.sh` in that order and stops at the first failure, naming the step
   that failed and the steps not run (its exit status is the failed step's). Provision and
   seed stay out of it: they are one-off setup, not a release.

6. `scripts/deploy/seed.sh test` — enters the **community-feedback-categories** taxonomy
   (`scripts/deploy/seed/community-feedback-categories.json`, copied into the image) through
   the job `taxonomy-service-test-seed`, run exactly like the migration job. Idempotent: if
   a taxonomy with that slug exists, nothing changes. Prints the outcome line from the job's
   logs. See "Seed taxonomies".

**After a rotation** add a new secret version, bump `SECRET_*_VERSION` in
`config/test.env`, commit, and deploy again. No secret value is ever committed: the
configuration holds secret NAMES and pinned VERSIONS only (a test checks it).

### Seed taxonomies

`python -m seed <file>` enters the taxonomy a seed file describes as **version 1, already
validated and active**, without the draft → submit → sign flow: the content was validated
outside the service, so the version records **no validation stage and no signature** (its
`GET …/validation` answers 404) and **no author**. If a taxonomy with the file's slug exists,
nothing is written (`SEED already present …`); otherwise the taxonomy, its version and the
active pointer are written in one transaction (`SEED created …`). Exit codes: 0 created or
present, 1 failure (nothing written), 2 usage or seed-file error.

Seed file: `{slug, name, description, countries, content_owner_team_id,
required_signatures, source?, groups: [{code, label_fr, description, categories: [{code,
label_fr, provenance_tags, definition, inclusion, exclusion, example}]}]}`; any other member
is refused. `source` becomes the version's label. The tree:

- one root term per group, in file order: `code`, fields `label` (fr) and `description` (en);
- one term per category under its group, in file order: `code`, fields `label` (fr),
  `definition`, `inclusion`, `exclusion`, `example` (en), then one `provenance_tag` (no
  language) per tag.

Codes are kept exactly as given (the group `other` and its category `other` share theirs:
codes are unique among siblings only).

### Importing own instructions

`python -m seed_own_instructions <file> --key K --name N --team <UUID> --author-oid <oid>
[--author-name NAME] [--description D] [--label L]` enters an entity dictionary file as
**version 1 of the own instructions `K`, validated and active**, if no own instructions have
that key (`SEED already present …` otherwise: nothing changes). The file, decoded as UTF-8, is
the body exactly (line endings included) and must be a valid dictionary (see "Own
instructions"). Unlike the taxonomy seed it does **not** bypass signing: it connects like the
migration (database settings) and asks the configured membership provider
(`TAXONOMY_MEMBERSHIP_PROVIDER`, the catalog by default) whether the author covers the team;
then one write creates the resource and its draft, submits it (the author signs it, which
validates it: one signature is required) and makes it active (`SEED created …`). The version
records its author, its validation stage and the author's signature; `--label` becomes its
label (its source). Exit codes: 0 created or present, 1 failure (nothing written: an author not
covering the team, an unreachable database or catalog), 2 usage or file error (the message
names the line of a malformed dictionary). No deploy script runs it yet.
