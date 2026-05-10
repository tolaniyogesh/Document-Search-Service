# Distributed Document Search Service

Enterprise-grade multi-tenant document search prototype — sub-500ms P95, 1000+ RPS, 10M+ documents.

## Stack

| Layer | Technology |
|---|---|
| API | Python 3.11 + FastAPI |
| Search | Elasticsearch 8.x (3-node cluster) |
| Cache + Rate Limiting | Redis 7 |
| Async Indexing | Redis Streams |
| Metrics | Prometheus + Grafana |
| Containerization | Docker Compose |

## Quick Start

```bash
# 1. Start the full stack
cp .env.example .env
docker compose up -d

# 2. Wait ~60s for Elasticsearch cluster formation, then verify:
curl http://localhost:8000/health

# 3. Seed sample data (10k docs across 3 tenants)
pip install -r requirements.txt
python scripts/seed_data.py --count 10000

# 4. Search
curl "http://localhost:8000/search?q=financial+report" -H "X-Tenant-ID: acme-corp"

# 5. Run tests
pytest tests/ -v
```

## API Endpoints

| Method | Path | Description |
|---|---|---|
| `POST` | `/documents` | Index a document |
| `GET` | `/documents/{id}` | Retrieve a document |
| `DELETE` | `/documents/{id}` | Delete a document |
| `GET` | `/search` | Full-text search (fuzzy + facets + highlights) |
| `GET` | `/health` | Health check with ES + Redis status |
| `GET` | `/metrics` | Prometheus metrics |

**Authentication**: `X-Tenant-ID: {tenant-id}` header (demo mode)  
**Production**: `Authorization: Bearer {JWT}` with `tenant_id` claim

See [docs/api-samples.md](docs/api-samples.md) for curl examples.

## Features

- **Full-text search** with BM25 relevance ranking
- **Fuzzy search** — typo-tolerant (`fuzziness: AUTO`)
- **Result highlighting** — matched terms highlighted in title and content
- **Faceted search** — aggregate by tags and authors
- **Multi-tenancy** — index-per-tenant isolation (docs_{tenant_id})
- **Caching** — Redis query cache (60s TTL, tenant-scoped keys)
- **Rate limiting** — per-tenant token bucket (100 RPS default)
- **Circuit breaker** — protects against ES failures
- **Async indexing** — Redis Streams + worker for high-throughput ingestion
- **Observability** — Prometheus metrics, structured JSON logs

## Project Structure

```
app/
  main.py              FastAPI app entry point
  config.py            Settings (env-driven)
  dependencies.py      FastAPI dependency injection
  api/
    middleware/
      auth.py          JWT + X-Tenant-ID middleware
      rate_limit.py    Per-tenant rate limiting
    routes/
      documents.py     POST/GET/DELETE /documents
      search.py        GET /search
      health.py        GET /health
  models/
    document.py        Pydantic models
    search.py          Search request/response models
  services/
    document_service.py  Document CRUD business logic
    search_service.py    Query building + cache logic
  core/
    elasticsearch.py   ES client + index management
    redis_client.py    Redis cache helpers
    circuit_breaker.py Circuit breaker pattern
    indexing_worker.py Redis Streams consumer

infrastructure/
  elasticsearch/       Index mapping template
  monitoring/          Prometheus config, Grafana provisioning

tests/
  unit/                Service-layer tests (mocked dependencies)
  integration/         API-layer tests
  load/                Locust load test (P95 validation)

scripts/
  seed_data.py         Generate sample documents
```

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — System design, data flows, API contracts, consistency model
- [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md) — 100x scalability, security, observability, SLA analysis
- [DOCUMENTATION.md](DOCUMENTATION.md) — Consolidated document + design rationale + AI usage note
- [docs/api-samples.md](docs/api-samples.md) — Complete curl examples

## Monitoring

- **Grafana**: http://localhost:3000 (admin/admin)
- **Prometheus**: http://localhost:9090
- **API docs**: http://localhost:8000/docs (Swagger UI)

## Load Testing

```bash
locust -f tests/load/locustfile.py \
  --headless -u 1000 -r 50 --run-time 120s \
  --host http://localhost:8000 \
  --html load_test_report.html
```
