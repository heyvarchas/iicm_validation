# TSG Inter IIT Submission Validator

Internal submission auditing platform built for the **Technology Students' Gymkhana (TSG), IIT Kharagpur** to automate verification for the **Inter IIT Cultural Meet 9.0 Digital Arts Cup**.

> **Current Status (Itch 2 — Centralized Competition Rules Engine):**  
> The centralized, YAML-backed official Digital Arts Cup rules engine is active and validated against the Inter IIT Cultural Meet 9.0 PDF rulebook (pages 1–11). All five competitions are exposed via versioned `/api/v1` API endpoints with full source provenance, ambiguity preservation, and dynamic React dashboard integration. Core Docker infrastructure, PostgreSQL + Redis connectivity, RQ worker runtime, and storage isolation from Itch 1 remain fully operational. Processing Stages 1–3 (file conversion, naming/reverse-image lookup, AI detection) and file upload ingestion will be implemented in subsequent iterations.

---

## 1. Project Overview

The platform is architected to process submissions across five Digital Arts Cup competitions:

- **Photoshop Battle** (`PSB`)
- **3D Sculpting Battle** (`3DS`)
- **Graphic Design Competition** (`GDC`)
- **3D Animation Competition** (`3DA`)
- **Design Marathon** (`DMR`)

Future processing will execute across three independently testable stages:

1. **Stage 1 — Format Validation:** File format inspection and automatic conversion (preserving original uploads untouched).
2. **Stage 2 — Naming & Image References:** Filename validation, traceable automatic renaming, and reverse-image reference identification.
3. **Stage 3 — AI Detection:** File-specific AI-generation likelihood assessment.

A consolidated audit report will be generated after all stages complete.

---

## 2. Technology Stack

| Layer | Technology |
| --- | --- |
| **Frontend** | React 18, Vite 5, TypeScript 5.6, Tailwind CSS 3.4, Lucide React |
| **Backend API** | Python 3.12, FastAPI 0.115, Uvicorn 0.32, Pydantic v2, SQLAlchemy 2.0 |
| **Database** | PostgreSQL 16 (`postgres:16.6-alpine`) |
| **Background Queue** | Redis 7.4 (`redis:7.4-alpine`) + RQ 2.0 |
| **Containerization** | Docker & Docker Compose |

---

## 3. Project Directory Structure

```text
.
├── frontend/
│   ├── public/
│   ├── src/
│   │   ├── components/       # UI building blocks (pipeline, stats, health, submission card)
│   │   ├── hooks/            # Custom hooks (live backend health polling)
│   │   ├── layouts/          # Application shell with sidebar & responsive header
│   │   ├── pages/            # Dashboard and navigation views
│   │   ├── services/         # Typed API clients
│   │   ├── types/            # Shared TypeScript interfaces
│   │   ├── utils/            # Competition metadata and formatters
│   │   ├── App.tsx
│   │   └── main.tsx
│   ├── Dockerfile
│   ├── package.json
│   └── vite.config.ts
│
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── router.py     # Versioned /api/v1 router
│   │   │   └── routes/       # Endpoint route modules (health.py, competitions.py, rules.py)
│   │   ├── core/             # Settings, structured JSON logging, exceptions, storage, competitions
│   │   ├── database/         # SQLAlchemy engine, DeclarativeBase, session dependency
│   │   ├── models/           # ORM models (ready for future submission entities)
│   │   ├── rules/            # Centralized Competition Rules Engine (models, loader, validator, registry, YAML configs)
│   │   │   └── competitions/ # Authoritative YAML configs for all 5 Digital Arts Cup events
│   │   ├── schemas/          # Pydantic v2 response/error schemas
│   │   ├── services/         # Business logic & future 3-stage pipeline boundary
│   │   ├── workers/          # Redis client, RQ queue, worker entrypoint, healthcheck
│   │   ├── utils/            # Shared helpers
│   │   └── main.py           # FastAPI application entrypoint
│   ├── rules/source/         # Authoritative IICM 9.0 Digital Arts Cup PDF rulebook
│   ├── tests/                # Pytest suite (health, rules engine, API contracts)
│   ├── requirements.txt
│   └── Dockerfile
│
├── storage/
│   ├── uploads/              # Raw incoming submissions (never overwritten)
│   ├── processed/            # Converted/renamed stage outputs
│   ├── reports/              # Generated consolidated audit reports
│   └── temp/                 # Transient scratch files during worker runs
│
├── docker-compose.yml
├── .env.example
├── .gitignore
├── Makefile
└── README.md
```

---

## 4. Prerequisites

- **Docker** (24+ recommended) and **Docker Compose** (`docker compose` v2+)
- **GNU Make** (optional, for convenience commands)

No local Python or Node.js installation is required to run the full stack via Docker.

---

## 5. Initial Setup

1. Clone the repository and enter the project directory:
   ```bash
   cd /path/to/iicm_validation
   ```
2. Create your local `.env` file from the provided template:
   ```bash
   cp .env.example .env
   ```
3. Review `.env` and update `POSTGRES_PASSWORD` (and `CORS_ORIGINS` / `VITE_API_BASE_URL` if deploying on a TSG server rather than `localhost`).

---

## 6. Environment Variable Configuration

All runtime configuration is loaded from `.env` (never commit `.env` to Git):

| Variable | Description | Default |
| --- | --- | --- |
| `APP_NAME` | Service display name | `TSG Inter IIT Submission Validator` |
| `APP_ENV` | Runtime environment (`development`, `production`) | `development` |
| `APP_VERSION` | Application semantic version | `0.1.0` |
| `LOG_LEVEL` | Structured log verbosity | `INFO` |
| `BACKEND_PORT` | Host port mapped to FastAPI | `8000` |
| `API_V1_PREFIX` | Versioned API route prefix | `/api/v1` |
| `CORS_ORIGINS` | Comma-separated allowed browser origins | `http://localhost:5173,http://127.0.0.1:5173` |
| `POSTGRES_USER` | PostgreSQL username | `tsg_validator` |
| `POSTGRES_PASSWORD` | PostgreSQL password (set securely in `.env`) | `change_me_in_env` |
| `POSTGRES_DB` | PostgreSQL database name | `tsg_submission_validator` |
| `POSTGRES_HOST` | Internal Docker hostname for PostgreSQL | `postgres` |
| `POSTGRES_PORT` | Internal PostgreSQL port | `5432` |
| `REDIS_HOST` | Internal Docker hostname for Redis | `redis` |
| `REDIS_PORT` | Internal Redis port | `6379` |
| `REDIS_DB` | Redis database index | `0` |
| `RQ_DEFAULT_QUEUE` | Primary RQ queue name | `submissions` |
| `RQ_JOB_TIMEOUT` | Default timeout (seconds) for long-running worker jobs | `1800` |
| `STORAGE_ROOT` | Storage root inside backend/worker containers | `/app/storage` |
| `FRONTEND_PORT` | Host port mapped to Vite frontend | `5173` |
| `VITE_API_BASE_URL` | Public URL used by the browser to reach FastAPI | `http://localhost:8000` |

PostgreSQL and Redis remain strictly inside the internal `tsg_validator_net` Docker bridge network and are not exposed publicly.

---

## 7. Starting the Application

Start all five services (`postgres`, `redis`, `backend`, `worker`, `frontend`) with one command:

```bash
make up
```

Or directly with Docker Compose:

```bash
docker compose up -d --build
```

Check service health:

```bash
make ps
```

View combined container logs:

```bash
make logs
```

---

## 8. Stopping the Application

Stop and remove running containers (preserving PostgreSQL and Redis Docker volumes and `./storage`):

```bash
make down
```

Or:

```bash
docker compose down
```

To also remove database and Redis volumes for a completely clean reset:

```bash
docker compose down -v
```

---

## 9. Access URLs

Once all containers report `healthy`:

- **Frontend Dashboard:** http://localhost:5173
- **Backend API Base:** http://localhost:8000
- **Interactive API Docs (Swagger UI):** http://localhost:8000/docs
- **Root Health Endpoint:** http://localhost:8000/health
- **Versioned Health Endpoint:** http://localhost:8000/api/v1/health
- **Competitions Registry:** http://localhost:8000/api/v1/competitions
- **Competition Detail:** `GET /api/v1/competitions/{competition_id}`
- **Submission Requirements:** `GET /api/v1/competitions/{competition_id}/requirements`
- **Competition Rules:** `GET /api/v1/competitions/{competition_id}/rules` (and `/rules/{rule_id}`)
- **Competition Penalties:** `GET /api/v1/competitions/{competition_id}/penalties`
- **Judging Criteria:** `GET /api/v1/competitions/{competition_id}/judging-criteria`
- **Rulebook Ambiguities:** http://localhost:8000/api/v1/rules/ambiguities
- **Rules Engine Health:** http://localhost:8000/api/v1/rules/health

---

## 10. Useful Makefile Commands

| Command | Purpose |
| --- | --- |
| `make up` | Ensure `.env` exists, build images if needed, and start all services |
| `make down` | Stop and remove containers |
| `make ps` | Inspect container status and health checks |
| `make logs` | Follow logs across all services |
| `make rebuild` | Rebuild all Docker images from scratch (`--no-cache`) and recreate containers |
| `make backend-shell` | Open a shell inside the `backend` container |
| `make frontend-shell` | Open a shell inside the `frontend` container |
| `make worker-shell` | Open a shell inside the `worker` container |
| `make test-backend` | Run the backend pytest test suite inside the `backend` container |

---

## 11. Rebuilding Containers

Whenever dependencies in `backend/requirements.txt` or `frontend/package.json` change, rebuild cleanly:

```bash
make rebuild
```

Or manually:

```bash
docker compose build --no-cache
docker compose up -d --force-recreate
```

---

## 12. Troubleshooting

- **Ports `5173` or `8000` already in use:**  
  Update `FRONTEND_PORT` or `BACKEND_PORT` in `.env` (and update `CORS_ORIGINS` / `VITE_API_BASE_URL` accordingly), then run `make up`.
- **Frontend shows "Backend Unreachable" or CORS error:**  
  Confirm `backend` is healthy (`make ps`), verify `VITE_API_BASE_URL` matches the host URL of the backend, and ensure your browser origin is listed in `CORS_ORIGINS` inside `.env`.
- **Worker container reports unhealthy:**  
  Inspect logs via `docker compose logs worker`. Ensure `redis` is healthy and `REDIS_HOST=redis` is set.
- **PostgreSQL authentication failure after changing `POSTGRES_PASSWORD`:**  
  PostgreSQL only initializes credentials when the `postgres_data` volume is empty. Run `docker compose down -v` and `make up` to re-initialize local development credentials.
- **Storage permission issues on Linux hosts:**  
  Ensure `./storage/{uploads,processed,reports,temp}` exists and is writable by Docker containers.
