# Architecture Design: Distributed Document Search Service

## 1. System Architecture

```
                           ┌──────────────────────────────────────────────┐
                           │              CLIENT TIER                      │
                           │  (Browser / API Consumer / CLI)               │
                           └──────────────────┬───────────────────────────┘
                                              │ HTTPS
                           ┌──────────────────▼───────────────────────────┐
                           │            LOAD BALANCER (nginx)              │
                           │     Round-robin · Health-check routing        │
                           └────┬───────────────────────────┬─────────────┘
                                │                           │
              ┌─────────────────▼──────────┐  ┌────────────▼──────────────┐
              │    API Instance 1           │  │    API Instance N          │
              │    FastAPI + Uvicorn        │  │    FastAPI + Uvicorn       │
              │    port 8000               │  │    port 8000               │
              │  ┌─────────────────────┐   │  │                            │
              │  │ TenantAuthMiddleware│   │  │  ← Stateless; scale via   │
              │  │ RateLimitMiddleware │   │  │    Docker replica / K8s HPA│
              │  │ Routes + Services   │   │  │                            │
              │  └─────────────────────┘   │  │                            │
              └────┬────────────┬──────────┘  └────────────────────────────┘
                   │            │
      ┌────────────▼──┐   ┌─────▼──────────────────────────────────────┐
      │  REDIS CLUSTER │   │        ELASTICSEARCH CLUSTER (3 nodes)      │
      │  port 6379     │   │                                            │
      │                │   │  ┌──────────┐ ┌──────────┐ ┌──────────┐   │
      │  · Query cache │   │  │  es01    │ │  es02    │ │  es03    │   │
      │  · Rate limits │   │  │ (master) │ │ (data)   │ │ (data)   │   │
      │  · Streams     │   │  └──────────┘ └──────────┘ └──────────┘   │
      └───────┬────────┘   │                                            │
              │             │  Index: docs_{tenant_id}                   │
              │             │  Shards: 2 primary, 1 replica each         │
              │             └────────────────────────────────────────────┘
      ┌───────▼────────┐
      │ INDEXING WORKER │
      │ (Redis Streams  │
      │  consumer)      │──────────────────── writes ──────────────────▶ ES
      └────────────────┘

      ┌─────────────────────────────────────────────────────────────────┐
      │                    OBSERVABILITY STACK                          │
      │   Prometheus (scrapes /metrics)  ←→  Grafana (dashboards)       │
      │   structlog (JSON → stdout → ELK/Loki)                          │
      └─────────────────────────────────────────────────────────────────┘
```

---

## 2. Data Flow Diagrams

### 2a. Document Indexing Flow

```
Client
  │
  │  POST /documents
  │  Headers: X-Tenant-ID: acme-corp
  │  Body: { title, content, metadata }
  │
  ▼
TenantAuthMiddleware
  │  validates X-Tenant-ID / JWT → sets request.state.tenant_id
  ▼
RateLimitMiddleware
  │  INCR rate:acme-corp in Redis (1s sliding window)
  │  → if > 100 RPS: return 429
  ▼
POST /documents route
  │
  ▼
document_service.index_document()
  ├─── ensure_tenant_index("acme-corp")
  │      └── if docs_acme-corp index missing: ES create index
  │
  ├─── XADD indexing:acme-corp {doc_id, payload}   → Redis Stream
  │      (durable async path for worker)
  │
  └─── ES index(docs_acme-corp, doc_id, body, refresh="wait_for")
         (synchronous for demo immediacy)
  │
  ▼
Return 202 { id, tenant_id, status: "indexed", indexed_at }

[Async path]
Indexing Worker (consumer group)
  ├── XREADGROUP indexing:acme-corp
  ├── process_message → ES bulk index
  └── XACK (at-least-once delivery)
```

### 2b. Search Flow

```
Client
  │
  │  GET /search?q=financial+report&page=1&size=10
  │  Headers: X-Tenant-ID: acme-corp
  │
  ▼
TenantAuthMiddleware → RateLimitMiddleware
  │
  ▼
GET /search route
  │
  ▼
search_service.search_documents()
  │
  ├── cache_key = "search:acme-corp:{sha256(q+page+size+filters)[:16]}"
  │
  ├── Redis GET cache_key
  │     HIT  ──────────────────────────────────────▶ return SearchResponse (cache_hit=true)
  │     MISS ─────────┐
  │                   ▼
  │            Build ES query:
  │              multi_match(fuzziness=AUTO) on [title^3, content]
  │              + highlight(title, content)
  │              + aggs(tags, authors)
  │              + pagination (from, size)
  │                   │
  │              ES search(docs_acme-corp, query)
  │                   │
  │            Parse hits → SearchHit[]
  │            Parse aggs → facets{}
  │                   │
  │            Redis SET cache_key (TTL 60s)
  │                   │
  └───────────────────▼
  Return 200 SearchResponse { total, took_ms, hits, facets, cache_hit=false }
```

---

## 3. Storage Strategy

### Elasticsearch — Primary Search Store

**Why Elasticsearch over alternatives:**

| Option | Verdict |
|---|---|
| PostgreSQL FTS | tsvector search works but no distributed sharding, no native facets/highlighting, degrades at 10M+ rows |
| Solr | Comparable to ES but more ops complexity, weaker Python SDK |
| Custom Inverted Index | Educational but cannot achieve sub-500ms P95 at 10M docs without months of optimization |
| **Elasticsearch 8.x** | **Purpose-built: BM25 scoring, fuzzy search, highlighting, aggregations, horizontal shards, NRT indexing** |

**Index-per-tenant model:**
- Each tenant gets `docs_{tenant_id}` index
- 2 primary shards × 1 replica = 6 shards across 3 nodes
- True data isolation: cross-tenant queries are architecturally impossible
- Per-tenant index settings (custom analyzers, field mappings)

### Redis — Cache + Rate Limiter + Message Queue

- **Query cache**: SHA-256 fingerprinted keys, 60s TTL, write-through on delete
- **Rate limiting**: `INCR rate:{tenant_id}` with 1s `EXPIRE` — atomic, no race conditions
- **Redis Streams**: `indexing:{tenant_id}` — consumer group with at-least-once delivery

### No Separate Relational DB

Elasticsearch is the system of record. Document metadata is stored within the ES document body. This avoids dual-write complexity and keeps the stack simpler for a prototype. In production, a metadata DB (PostgreSQL) would store tenant configs, API keys, and audit logs.

---

## 4. API Design

### Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/documents` | X-Tenant-ID | Index a new document |
| `GET` | `/documents/{id}` | X-Tenant-ID | Retrieve document by ID |
| `DELETE` | `/documents/{id}` | X-Tenant-ID | Remove document |
| `GET` | `/search` | X-Tenant-ID | Full-text search with facets |
| `GET` | `/health` | None | Health check with dependency status |
| `GET` | `/metrics` | None | Prometheus metrics |

### Request / Response Examples

**POST /documents**
```json
// Request
POST /documents
X-Tenant-ID: acme-corp
Content-Type: application/json

{
  "title": "Q3 2026 Financial Report",
  "content": "Revenue grew 23% YoY driven by enterprise segment...",
  "metadata": {
    "author": "Jane Smith",
    "tags": ["finance", "quarterly"],
    "created_at": "2026-04-30"
  }
}

// Response 202
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "tenant_id": "acme-corp",
  "status": "indexed",
  "indexed_at": "2026-05-04T10:30:00Z"
}
```

**GET /search**
```json
// Request
GET /search?q=financial+report&page=1&size=10&tags=finance
X-Tenant-ID: acme-corp

// Response 200
{
  "query": "financial report",
  "total": 247,
  "page": 1,
  "size": 10,
  "took_ms": 38,
  "cache_hit": false,
  "hits": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "score": 4.82,
      "title": "Q3 2026 Financial Report",
      "highlight": {
        "title": ["Q3 2026 <em>Financial Report</em>"],
        "content": ["Revenue grew 23% YoY... <em>financial</em> performance..."]
      },
      "metadata": { "author": "Jane Smith", "tags": ["finance", "quarterly"] }
    }
  ],
  "facets": {
    "tags": [
      {"key": "finance", "count": 145},
      {"key": "quarterly", "count": 89}
    ],
    "authors": [
      {"key": "Jane Smith", "count": 23}
    ]
  }
}
```

**GET /health**
```json
// Response 200
{
  "status": "healthy",
  "version": "1.0.0",
  "dependencies": {
    "elasticsearch": { "status": "green", "response_ms": 4 },
    "redis": { "status": "connected", "response_ms": 1 }
  }
}
```

---

## 5. Consistency Model and Trade-offs

| Aspect | Decision | Trade-off |
|---|---|---|
| Write consistency | Elasticsearch `refresh=wait_for` (default) | Slightly higher write latency (~10ms) vs truly async; guarantees document searchable after API returns |
| Read consistency | Near-real-time (NRT, 1s refresh interval) | A document indexed at T=0 may not appear in search until T=1s; acceptable for document search |
| Cache consistency | 60s TTL + explicit invalidation on delete | Deleted documents may appear in search results for up to 60s (or until cache expires) |
| Worker queue | At-least-once delivery via Redis Streams XACK | Duplicate indexing possible; ES upsert is idempotent so no data corruption |
| Multi-tenant isolation | Index-per-tenant | Stronger than field-filter approach; no risk of tenant_id filter being accidentally omitted |

---

## 6. Caching Strategy

```
Incoming Search Request
        │
        ▼
  [L2: Redis Cache]  ──── HIT ──▶  Return cached SearchResponse (≈1ms)
        │
       MISS
        │
        ▼
  [Elasticsearch]  ──────────────▶  Build + execute query (10–200ms)
        │
        ▼
  Cache result in Redis (TTL: 60s)
        │
        ▼
  Return SearchResponse
```

- **Key design**: `search:{tenant_id}:{sha256(q+page+size+tags+author)[:16]}`
- **Tenant scoping**: cache key includes tenant_id — impossible to serve another tenant's results
- **Invalidation**: On `DELETE /documents/{id}`, all `search:{tenant_id}:*` keys are deleted via SCAN (non-blocking)
- **Cache hit rate**: Hot queries (common search terms) achieve >80% hit rate in typical enterprise workloads
- **TTL rationale**: 60s balances freshness vs ES load reduction. Configurable via `CACHE_TTL_SECONDS`

---

## 7. Message Queue — Redis Streams

```
POST /documents ──▶  XADD indexing:{tenant_id} {doc_id, payload}
                              │
                     Redis Stream (persistent ring buffer)
                              │
                    XREADGROUP (consumer group: "indexing-workers")
                              │
                     Indexing Worker Process
                              │
                     ES bulk index (batches of 50)
                              │
                     XACK (commit offset)
```

**Why Redis Streams over Kafka:**
- No additional broker to operate for a prototype
- Sufficient for 1000+ docs/sec ingestion rate
- Consumer groups provide at-least-once semantics
- In production: swap for Kafka/Kinesis with zero service-layer changes

**Failure modes handled:**
- Worker crash: messages remain in PEL (pending entry list), reclaimed on restart
- ES down: messages accumulate in stream (configurable max length); circuit breaker protects API

---

## 8. Multi-Tenancy Approach

### Index-per-Tenant

```
Elasticsearch Cluster
├── docs_acme-corp     (Tenant A — isolated index)
│     ├── shard 0 (primary)
│     ├── shard 0 (replica)
│     ├── shard 1 (primary)
│     └── shard 1 (replica)
├── docs_globex-inc    (Tenant B — isolated index)
└── docs_initech       (Tenant C — isolated index)
```

**Isolation guarantees:**
1. **Storage isolation**: Each tenant's documents live in a dedicated index — no shared storage
2. **Query isolation**: API always routes to `docs_{tenant_id}` — cross-tenant queries require explicit index specification, which the API never does
3. **Auth isolation**: `X-Tenant-ID` / JWT `tenant_id` claim enforced at middleware layer before any service logic runs
4. **Cache isolation**: Cache keys include `tenant_id` prefix — cache entries are never shared across tenants
5. **Rate limit isolation**: Redis key `rate:{tenant_id}` — one tenant cannot exhaust another's quota

**Tenant lifecycle:**
- Provision: `ensure_tenant_index()` creates index on first document write (lazy init)
- Offboard: Drop `docs_{tenant_id}` index — complete data deletion
- Per-tenant settings: Index can be tuned (shard count, analyzers) independently
