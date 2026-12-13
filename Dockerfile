# syntax=docker/dockerfile:1
# The taxonomy service. One image, two commands:
#   (default)            the API: uvicorn on $PORT (8080 on Cloud Run), probe GET /health
#   python -m migrate    alembic upgrade head against the configured database (a Cloud Run job,
#                        run by scripts/deploy/deploy.sh before the service is deployed)
#   python -m seed FILE  enters a seed file's taxonomy, validated and active, if absent (a
#                        Cloud Run job, run by scripts/deploy/seed.sh)
#   python -m seed_own_instructions FILE --key K ...  imports an entity dictionary as own
#                        instructions version 1, signed by its covering author, validated and
#                        active, if absent (no deploy script runs it yet)
# Migrations are NOT run when the API starts.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

COPY alembic.ini ./
COPY migrations ./migrations
# The seed files (python -m seed /app/seed/<file>, run by scripts/deploy/seed.sh).
COPY scripts/deploy/seed ./seed

RUN useradd --create-home --uid 10001 app
USER app

ENV PYTHONPATH=/app/src \
    PORT=8080
EXPOSE 8080

CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips='*'"]
