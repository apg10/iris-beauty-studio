# Local Development

## Overview

BarberOS backend runs as a stateless Django/Gunicorn API. Local development requires PostgreSQL and Redis, started via Docker Compose. Customer and Admin PWAs are independent React/Vite applications served separately (e.g., by Nginx) — not by Django.

## Local Services

Local infrastructure is defined in the root `docker-compose.yml`:

| Service | Image | Port | Purpose |
|---|---|---|---|
| `postgres` | postgres:16-alpine | 5432 | Database (PostgreSQL) |
| `redis` | redis:7-alpine | 6379 | Cache / Celery broker |

Start with:

```bash
docker compose up -d postgres redis
```

## Backend Configuration

The backend reads the following environment variables (see `.env.example`):

- `DATABASE_URL` — PostgreSQL connection string (e.g., `postgres://barberos:barberos@localhost:5432/barberos`)
- `REDIS_URL` — Redis connection string (e.g., `redis://localhost:6379/0`)
- `CELERY_BROKER_URL` — Celery message broker
- `DJANGO_SECRET_KEY` / `DJANGO_DEBUG` / `DJANGO_ALLOWED_HOSTS`

## Health Endpoints

| Endpoint | Purpose | Dependencies Checked |
|---|---|---|
| `GET /healthz/` | Liveness probe | None — always returns 200. |
| `GET /readyz/` | Readiness probe | PostgreSQL (via cursor) and Redis (via ping). Returns 503 if either fails. |

Kubernetes readiness probes should target `/readyz/`. Liveness probes should target `/healthz/`.

## Testing

Pytest is configured in `backend/pytest.ini`. Tests mock external dependencies so they can run without live PostgreSQL or Redis:

```bash
cd backend
pytest
```

## Installation Notes

Django and pytest dependencies are listed in `backend/pyproject.toml` under `[dependencies]` and `[project.optional-dependencies]`. They must be installed (e.g., via `pip install -e ".[dev]"`) before Django management commands or pytest checks pass.

Docker is required for local PostgreSQL and Redis services but **not** for running the test suite — health endpoint tests mock both DB and Redis.

## Kubernetes

No Kubernetes manifests exist in this task. They will be added in a separate task when deployment tooling is ready.
