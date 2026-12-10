# TSG Inter IIT Submission Validator

Internal submission auditing platform built for the **Technology Students' Gymkhana (TSG), IIT Kharagpur** to automate verification for the **Inter IIT Cultural Meet 9.0 Digital Arts Cup**.

> **Current Status (Itch 4 — Stage 2 Naming Convention & Image Source Discovery):**  
> Core Docker infrastructure (Itch 1), centralized YAML competition rules engine (Itch 2), Stage 1 submission ingestion/format validation/conversion (Itch 3), and Stage 2 naming convention validation, idempotent renaming, embedded image extraction, deduplication, and reverse-image source discovery (Itch 4) are operational. Stage 3 (AI Detection) is forthcoming.

---

## 1. Project Overview

The platform is architected to process submissions across five Digital Arts Cup competitions:

- **Photoshop Battle** (`photoshop_battle` → `PSB`)
- **Design Marathon** (`design_marathon` → `DM`)
- **Online 3D Animation** (`3d_animation_competition` → `O3DA`)
- **3D Sculpting** (`3d_sculpting_battle` → `3DS`)
- **Online Graphic Design** (`graphic_design_competition` → `OGD`)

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
- **Stage 2 Naming & Provider Config:** http://localhost:8000/api/v1/naming/config
- **Submissions API:** `POST/GET /api/v1/submissions`, `GET /api/v1/submissions/{id}/stage1`, `GET /api/v1/submissions/{id}/stage2`, `GET /api/v1/submissions/{id}/stage2/progress`, `POST /api/v1/submissions/{id}/stage2/run`, `GET /api/v1/submissions/{id}/stage2/naming`, `GET /api/v1/submissions/{id}/stage2/naming/{file_id}`, `GET /api/v1/submissions/{id}/stage2/images`, `GET /api/v1/submissions/{id}/stage2/images/{image_id}`, `GET /api/v1/submissions/{id}/stage2/images/{image_id}/thumbnail`, `GET /api/v1/submissions/{id}/download`

---

## 9A. Stage 2 — Naming Convention & Reverse Image Search Setup

### Official Naming Convention

Every submitted file is validated and standardized to:

`<IIT_CODE>_<EVENT_CODE>_<ORIGINAL_FILENAME>` (e.g., `47_PSB_final_submission.psd`)

- **Confirmed IIT Code:** Configured via `IIT_CODE` (default `47`) for online/confirmed events, plus optional per-competition overrides `COMPETITION_IIT_CODES` (e.g., `design_marathon:52`).
- **Fixed Temporary IIT Code (`37`):** Configured via `TEMPORARY_IIT_CODE` (default `37`) and `TEMPORARY_IIT_CODE_COMPETITIONS` (default `design_marathon`, the competition explicitly defined as `Offline Group Event` in the rulebook). Random IIT codes are **never** generated. The temporary code is persisted in submission metadata across Stage 2 reruns so every file in a submission uses the same code, and is explicitly labelled `TEMPORARY` in the UI, manifests, and audit reports. Once the official code is released, update `.env` (`COMPETITION_IIT_CODES` or `TEMPORARY_IIT_CODE_COMPETITIONS`) and re-run Stage 2 (`POST /api/v1/submissions/{id}/stage2/run`).
- **Immutability & Idempotency:** Original uploads (`storage/uploads/{id}/original`) and Stage 1 outputs (`storage/processed/{id}/stage1`) are never overwritten. Stage 2 writes renamed copies into `storage/processed/{id}/stage2`, verifies SHA-256 integrity, preserves directory hierarchy, disambiguates filename collisions (`__conflict_N`), and never double-prefixes files across repeated runs.

### Image Extraction & Filtering Criteria

Stage 2 extracts raster images from:
- **Standalone images:** JPEG, PNG, WebP, BMP, TIFF, GIF (HEIF/AVIF where Pillow supports decoding).
- **Documents:** PDF (`pypdf` XObject extraction with page/index location), DOCX (`word/media/*`), PPTX (`ppt/media/*` mapped to slide numbers), ODT (`Pictures/*`).
- **Design/Project files (safe read-only adapters):** PSD (Pillow composite + exposed layers), Blender `.blend` (raw or gzipped read-only BHead block scan for packed raster textures), Krita `.kra` (`mergedimage.png`), PDF-compatible `.ai`. Unsupported proprietary formats (e.g., `.ztl`, `.zpr`, `.c4d`, `.fbx`, `.psb`) and corrupted images are explicitly recorded as `not_assessable` with an explanation.
- **Filtering:** Video frames are skipped by default (`IMAGE_EXTRACTION_EXTRACT_VIDEO_FRAMES=false`). Tiny icons/UI chrome (`width < 32`, `height < 32`, `area < 1024`, aspect ratio > `20:1`, or embedded `favicon`/`icon_16` assets ≤ 64px) are marked `filtered_out` rather than sent to external search APIs.
- **Deduplication:** Identical images (SHA-256) preserve parent-file traceability while reusing search results. Near-duplicates (64-bit dHash Hamming distance ≤ `IMAGE_NEAR_DUPLICATE_HAMMING_THRESHOLD`, default `6`) are flagged without discarding distinct images.

### Reverse Image Search Providers & Cost Considerations

Stage 2 uses a provider abstraction (`app/processing/image_source_discovery/`) supporting direct image uploads (keeping private competition submissions off the public internet):

1. **Google Cloud Vision API (`WEB_DETECTION`, default `REVERSE_IMAGE_SEARCH_PROVIDER=google_vision`):**
   - **Setup:** Enable the Cloud Vision API in Google Cloud Console, create an API key restricted to Cloud Vision API, and set `GOOGLE_VISION_API_KEY=<your-key>` in `.env`. The key is sent via the `X-Goog-Api-Key` HTTP header and never exposed to the frontend.
   - **Cost:** First 1,000 Web Detection units/month are free; approximately \$3.50 per 1,000 units thereafter (check current Google Cloud Vision pricing).
2. **TinEye Commercial REST API (`REVERSE_IMAGE_SEARCH_PROVIDER=tineye`):**
   - **Setup:** Subscribe to a TinEye API bundle and set `TINEYE_API_KEY=<your-key>` in `.env`.
   - **Cost:** Prepaid search bundles (e.g., 5,000 searches starting around \$200 USD; check current TinEye API pricing).

If no API key is configured (or `REVERSE_IMAGE_SEARCH_PROVIDER=none`), Stage 2 explicitly reports `provider_not_configured` and **never fabricates search results**.

### Similarity / Reliability Score Calculation

Provider responses do not supply calibrated probabilities. Stage 2 computes a transparent **composite similarity/reliability score** (`0.00`–`1.00`, explicitly labeled as a similarity/reliability score rather than a probability):
- **Google Vision `full_matching_image` on a source page:** base `0.90`, `+0.04` if corroborated in top-level `fullMatchingImages`, `+0.02` if page title is present, `+0.01` if matched image URL validates (max `0.97`).
- **Google Vision direct `full_matching_image` (no host page):** `0.86`.
- **Google Vision `partial_matching_image`:** `0.72`–`0.80` (below default `0.85` high-confidence threshold).
- **Google Vision `visually_similar_image`:** capped at `0.45` (never classified as a verified high-confidence match).
- **TinEye:** normalized `score / 100.0` (`+0.03` with validated backlink + matched image URL, max `0.98`).
- Only validated public `http(s)` URLs meeting `REVERSE_IMAGE_SEARCH_HIGH_CONFIDENCE_THRESHOLD` (default `0.85`) appear as primary results (maximum **2** per image). If none meet the threshold, the result is marked `no_reliable_match` (`"No reliable online match found."`) and never implies AI generation.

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
