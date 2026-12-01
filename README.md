# AI Knowledge Assistant

A full-stack RAG (Retrieval-Augmented Generation) application: users upload documents and ask questions about them, and answers cite their sources.

**Providers matter.** With `openai` providers, search is semantic and answers come from the model. The default `mock` providers are for development: search only finds the exact text of your question inside a document, and answers are placeholders.

Deploying? Start with [DEPLOYMENT_CHECKLIST.md](DEPLOYMENT_CHECKLIST.md). Current verification status and known limitations: [DEPLOYMENT_READINESS_SUMMARY.md](DEPLOYMENT_READINESS_SUMMARY.md).

## Architecture

```
┌─────────────┐     ┌──────────────────┐     ┌────────────┐
│   Frontend   │────▶│   FastAPI Backend │────▶│ PostgreSQL  │
│  React/Vite  │     │    (Python 3.12)  │     │ + pgvector  │
└─────────────┘     └──────────────────┘     └────────────┘
                            │
                   ┌────────┴────────┐
                   │   LLM Provider   │
                   │ (OpenAI / Mock)  │
                   └─────────────────┘
```

## Features

- **Accounts**: invitation-only registration in production, JWT sessions, Argon2 password hashing
- **Documents**: PDF, TXT and DOCX; 10 MB per file, 400,000 characters of text, 500 PDF pages
- **Search and answers**: pgvector similarity search with OpenAI embeddings, source citations, streaming
- **Chats**: saved history with citations
- **Limits**: per-user daily question limit, per-IP rate limits, request size limits
- **Operations**: HTTPS proxy, health checks, protected metrics, backup, restore and rollback scripts
- **Frontend**: dashboard, documents and chat

## Tech Stack

- **Backend**: Python 3.12, FastAPI, SQLAlchemy (async), Pydantic v2
- **Database**: PostgreSQL 16 + pgvector
- **Auth**: JWT (PyJWT), Argon2 password hashing (pwdlib)
- **LLM**: OpenAI API / Mock provider
- **Frontend**: React 19, TypeScript, Vite, oxlint
- **Testing**: pytest, vitest, @testing-library/react
- **Deployment**: Docker Compose

## Quick Start (Development)

### Prerequisites

- Python 3.12+
- PostgreSQL 16 with pgvector
- Node.js 20+ (for frontend development)

### Setup

```bash
# Clone and setup
git clone <repo-url>
cd ai-knowledge-assistant

# Copy environment file
cp .env.example .env

# Edit .env with your settings (especially APP_JWT_SECRET_KEY)
python -c "import secrets; print(secrets.token_urlsafe(64))"
# Paste the output into APP_JWT_SECRET_KEY in .env

# Install Python dependencies (exact, hash-checked versions)
pip install --require-hashes -r requirements-dev.lock
pip install --no-deps -e .

# Run database migrations
alembic upgrade head

# Start development server
uvicorn app.main:app --reload --port 8000

# In another terminal, start the frontend
cd frontend && npm install && npm run dev
```

### Docker Compose (Development)

```bash
docker compose up --build
```

The app (API and built frontend) is at http://localhost:8000, with API docs at
http://localhost:8000/docs. There is no separate frontend container: for a
frontend with live reload on port 3000, run `npm run dev` in `frontend/`.
This development setup also publishes PostgreSQL (5432) and Redis (6379) with a
default password. **Never run it on a server.**

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `APP_ENVIRONMENT` | `development` | `development`, `test`, `staging`, `production` (set by the production compose file) |
| `APP_DATABASE_URL` | see `.env.example` | Set by Compose in containers |
| `APP_REDIS_URL` | empty | Redis for rate limits; set by Compose in containers |
| `APP_LOG_LEVEL` | `INFO` | Log level |
| `APP_JWT_SECRET_KEY` | none | Required in production, at least 32 characters |
| `APP_ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Sign-in lifetime |
| `APP_METRICS_TOKEN` | empty | Required in production, at least 16 characters |
| `APP_CORS_ORIGINS` | localhost:3000 and :5173 | JSON list; `*` is rejected in production |
| `APP_ALLOWED_EMAILS` | empty | Who may register. Empty: open in development, closed in production |
| `APP_DAILY_QUESTION_LIMIT` | `50` | Questions per user per UTC day |
| `APP_LLM_PROVIDER` | `mock` | `openai` or `mock` |
| `APP_EMBEDDING_PROVIDER` | `mock` | `openai` or `mock` |
| `APP_OPENAI_API_KEY` | empty | Required when a provider is `openai` |
| `APP_LLM_MODEL` | `gpt-4o-mini` | Answer model |
| `APP_LLM_TEMPERATURE` | `0.7` | Model temperature |
| `APP_LLM_MAX_TOKENS` | `1024` | Longest answer |
| `APP_LLM_TIMEOUT` | `60` | Provider timeout in seconds |
| `APP_EMBEDDING_MODEL` | `text-embedding-3-small` | Changing it means uploading documents again |
| `APP_EMBEDDING_DIMENSION` | `1536` | Must match the embedding model |
| `APP_CHUNK_SIZE` | `500` | Characters per text section |
| `APP_CHUNK_OVERLAP` | `100` | Characters shared by neighbouring sections |
| `APP_MAX_EXTRACTED_CHARS` | `400000` | Most text per document |
| `APP_MAX_CHUNKS_PER_DOCUMENT` | `1200` | Most sections per document |
| `APP_RATE_LIMIT_DEFAULT` | `60/minute` | Per IP, other endpoints |
| `APP_RATE_LIMIT_AUTH` | `10/minute` | Per IP, register and sign in |
| `APP_RATE_LIMIT_UPLOAD` | `20/hour` | Per IP, uploads |
| `APP_RATE_LIMIT_RAG` | `30/minute` | Per IP, `/rag/search` |
| `APP_RATE_LIMIT_QA` | `20/minute` | Per IP, question endpoints |

Production also uses `APP_DOMAIN` and `POSTGRES_PASSWORD`; see
`.env.production.example`.

## Production Deployment

One server running Docker Compose: **Caddy** (HTTPS, the only public service),
the **api** container (FastAPI and the built frontend), a one-shot **migrate**
job that must succeed before the API starts, **PostgreSQL** with pgvector and
**Redis**. The API port is bound to `127.0.0.1` for checks on the server.

Follow [DEPLOYMENT_CHECKLIST.md](DEPLOYMENT_CHECKLIST.md). Backups, restore and
rollback: [deploy/BACKUP_AND_ROLLBACK.md](deploy/BACKUP_AND_ROLLBACK.md).
`deploy/nginx.example.conf` is only an alternative for people who replace Caddy;
do not run both.

## Database

### Migrations

```bash
# Run all migrations
alembic upgrade head

# Create a new migration
alembic revision --autogenerate -m "description"
```

### Tables

- `users` — User accounts with password hashes and preferences
- `documents` — Uploaded document metadata and content
- `document_chunks` — Text chunks from documents
- `chunk_embeddings` — pgvector embeddings for chunks
- `conversations` — Chat conversations
- `messages` — Conversation messages

### Backup & Recovery

Use `scripts/backup.sh` and `scripts/restore.sh`. Full steps are in
[deploy/BACKUP_AND_ROLLBACK.md](deploy/BACKUP_AND_ROLLBACK.md).

## API Endpoints

### Authentication

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/auth/register` | Register a new user |
| POST | `/api/v1/auth/login` | Login and get JWT token |

### Documents

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/documents/upload` | Upload a document (PDF/TXT/DOCX) |
| GET | `/api/v1/documents/` | List user's documents |
| GET | `/api/v1/documents/{id}` | Get document details |
| DELETE | `/api/v1/documents/{id}` | Delete a document |

### RAG

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/rag/search` | Search document chunks |
| POST | `/api/v1/rag/ask` | Ask a question using RAG |
| POST | `/api/v1/rag/ask/stream` | Ask with streaming response |

### QA

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/qa/ask` | Ask question (creates conversation) |
| POST | `/api/v1/qa/ask/stream` | Ask with SSE streaming |

### Conversations

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/conversations/` | Create conversation |
| GET | `/api/v1/conversations/` | List conversations |
| GET | `/api/v1/conversations/{id}` | Get conversation with messages |
| PUT | `/api/v1/conversations/{id}` | Update conversation |
| DELETE | `/api/v1/conversations/{id}` | Delete conversation |
| POST | `/api/v1/conversations/{id}/messages` | Add message |

### Health & Monitoring

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/health` | Liveness probe (200 if app is running) |
| GET | `/health/ready` | Readiness probe (verifies DB + Redis) |
| GET | `/metrics` | Prometheus metrics |

### Users

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/users/me/preferences` | Get preferences |
| PATCH | `/api/v1/users/me/preferences` | Update preferences |
| GET | `/api/v1/users/me/profile` | Get user profile |

## Testing

### Backend

```bash
# Run all tests
pytest

# Run with verbose output
pytest -v

# Run specific test file
pytest tests/test_auth.py -v

# Lint check
ruff check src/ tests/

# Format check
ruff format --check src/ tests/
```

### Frontend

```bash
cd frontend

# Run all checks
npm run lint        # oxlint (0 warnings, 0 errors)
npm run typecheck   # TypeScript compilation
npm run test        # vitest unit tests
npm run build       # Production build
```

## Deployment Smoke Test

`scripts/smoke-test.sh` signs in, uploads a small document, and requires
`/rag/search`, both `/rag/ask` endpoints and both `/qa/ask` endpoints to **cite
that document**, including complete streams and saved citations. It then removes
what it created. It also checks health, the frontend, metrics and preferences.

```bash
# On the server, through the local port (also checks containers and metrics)
METRICS_TOKEN=... COMPOSE_PROJECT_NAME=... \
SMOKE_TEST_EMAIL=... SMOKE_TEST_PASSWORD=... SMOKE_EXPECT_PROVIDER=openai \
  bash scripts/smoke-test.sh http://127.0.0.1:8000

# From anywhere, through the public address
SMOKE_PUBLIC=1 SMOKE_TEST_EMAIL=... SMOKE_TEST_PASSWORD=... \
SMOKE_EXPECT_PROVIDER=openai bash scripts/smoke-test.sh https://your-domain
```

The smoke account's email must be in `APP_ALLOWED_EMAILS`. Use a dedicated
account and a password you set yourself. Each run uses 4 questions of its daily
limit, and with OpenAI it costs a little. Exit code `0` means every check
passed. Requires `bash` and `curl`.

## Monitoring

### Prometheus

The `/metrics` endpoint exposes Prometheus-compatible metrics:

```yaml
# prometheus.yml
scrape_configs:
  - job_name: ai-knowledge-assistant
    metrics_path: /metrics
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/aika_metrics_token
    static_configs:
      - targets: ["api:8000"]  # on the private Docker network
    scrape_interval: 15s
```

In production `/metrics` needs `APP_METRICS_TOKEN`, and Caddy answers 404 for it
on the public address. Prometheus itself is not part of this setup.

**Available metrics:**

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `http_requests_total` | Counter | method, endpoint, status | Total HTTP requests |
| `http_request_duration_seconds` | Histogram | method, endpoint | Request latency |
| `http_requests_in_flight` | Gauge | — | Requests being processed |
| `documents_uploaded_total` | Counter | none | Documents uploaded |
| `conversations_created_total` | Counter | none | Conversations created |
| `qa_questions_total` | Counter | provider | QA questions asked |
| `qa_latency_seconds` | Histogram | provider | QA response latency |
| `rag_search_total` | Counter | — | RAG search requests |
| `rag_chunks_returned` | Histogram | — | Chunks per RAG search |

Path parameters are normalised to `{id}` for low-cardinality labels.

## Logging

Standard Python logging to the container output, level set by `APP_LOG_LEVEL`.

- Logged errors keep the exception type, database error code and file/line
  frames, and show `[message omitted]` instead of the message, which could quote
  user data.
- The OpenAI and HTTP connection libraries never log below `INFO`, so debug
  logging does not record what is sent to the provider.
- This does not filter every possible log line. Treat logs as sensitive.
- No log size limit is configured by this project; check your Docker host's log
  rotation.

```bash
docker compose --env-file .env.production -f docker-compose.yml -f docker-compose.prod.yml logs --tail=100 api
```

## Troubleshooting

In production, add `--env-file .env.production -f docker-compose.yml -f docker-compose.prod.yml`
to every `docker compose` command.

| Symptom | Check |
|---|---|
| `migrate` exits with an error | `docker compose ... logs migrate` |
| `api` keeps restarting | `docker compose ... logs api` shows which setting was rejected (values are not printed). A `cors_origins` error means the JSON list is malformed |
| HTTPS or certificate errors | `docker compose ... logs caddy`; DNS must point at the server and ports 80 and 443 must be open |
| `/health/ready` is 503 | PostgreSQL or Redis is unreachable; the API reconnects by itself |
| Registration refused | The address is not in `APP_ALLOWED_EMAILS` (restart the API after changing it) |
| "Daily question limit reached" | Resets at midnight UTC; see `APP_DAILY_QUESTION_LIMIT` |
| Upload refused | PDF, TXT or DOCX; see the size limits under Features |
| "AI provider is misconfigured" | The OpenAI key or project permissions |
| "AI provider rate limit reached" | OpenAI rate limit, quota or your hard spend limit |
| Redis is down | The API keeps working, with per-process rate limits |
| `Can't locate revision` after checking out old code | Use `scripts/rollback.sh`; see the backup and rollback guide |

In development, `APP_JWT_SECRET_KEY` must be set in `.env`, and the Vite dev
server forwards `/api` to `localhost:8000`.
