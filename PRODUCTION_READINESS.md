# Production Readiness Analysis

## Current Prototype Status

The prototype demonstrates core architectural patterns but requires the following hardening for production deployment. This document is a realistic gap analysis — not just a wishlist.

---

## 1. Scalability: Handling 100x Growth

### Current State
- Single API instance, 3-node ES cluster, single Redis, 1 worker
- Handles ~10M documents across 3 tenants

### 100x Path (1B documents, 100,000 RPS)

**Elasticsearch Scaling:**
```
Current:  3 nodes × 2 shards = 6 shards
100x:     30+ data nodes; increase shards per index to 5–10 for large tenants
          Enable Index Lifecycle Management (ILM):
            Hot tier (NVMe SSDs) → Warm tier (HDDs) → Cold tier (object storage)
          Introduce dedicated master nodes (3) separate from data nodes
          Use force-merge on read-only indices to reduce segment count
```

**API Layer Scaling:**
```
Current:  Single FastAPI process
100x:     Kubernetes HPA based on CPU + custom RPS metric
          Target: 1 pod per ~2000 RPS (async uvicorn handles ~2000 concurrent connections)
          100,000 RPS → ~50 API pods behind load balancer
          Connection pool to ES: elasticsearch-py AsyncElasticsearch with sniffing enabled
```

**Redis Scaling:**
```
Current:  Single Redis node
100x:     Redis Cluster (6 nodes: 3 primary + 3 replica)
          Cache key space sharding is automatic
          Rate limiter must switch to Redis EVAL Lua script for atomic multi-key ops
          Consider Dragonfly for 25x throughput on same hardware
```

**Worker Scaling:**
```
Current:  Single indexing worker
100x:     Replace Redis Streams with Apache Kafka (100+ partitions)
          K8s Deployment: scale workers independently of API
          Use ES bulk API with adaptive batch sizing
          Target: 100,000 docs/sec indexing throughput with 30 worker pods
```

**Cost Projection (AWS, 100x scale):**
```
ES:       30 × r6g.2xlarge (8 vCPU, 64GB)    ~$12,000/month
API:      50 × c6g.xlarge (4 vCPU, 8GB)       ~$2,000/month
Redis:    2 × cache.r6g.2xlarge cluster        ~$800/month
Kafka:    3 × kafka.m5.2xlarge                 ~$1,500/month
Total:                                         ~$16,300/month
Cost Optimization: Spot instances for workers (-70%), Reserved ES nodes (-40%)
→ Realistic: ~$7,000/month for 100x workload
```

---

## 2. Resilience

### Circuit Breaker (implemented in prototype)
```python
# Current: 5 failures → OPEN for 30s
# Production tuning:
failure_threshold: 10          # avoid false positives under burst traffic
recovery_timeout: 60s          # give ES time to recover from GC pause
half_open_probe_count: 3       # confirm recovery with 3 successful probes before closing
```

### Retry Strategy
```python
# Elasticsearch: exponential backoff with jitter
retry_on_timeout=True
max_retries=3
# Jitter: sleep = min(cap, base * 2^attempt) + random(0, jitter)
# Values: base=100ms, cap=10s, jitter=100ms
# This prevents thundering herd on ES restart
```

### Failover Mechanisms
```
Elasticsearch:
  - 3-node cluster with 1 replica per shard: survives 1 node failure with zero downtime
  - ES master election: cluster functional as long as ≥2 master-eligible nodes
  - ES snapshot to S3 every 6 hours; restore SLA: <2 hours

Redis:
  - Redis Sentinel (3 sentinels): automatic primary failover in <30s
  - Or Redis Cluster: no Sentinel needed, built-in partition tolerance
  - Application fallback: on Redis failure, bypass cache and rate limiting (degrade gracefully)

API:
  - Health check endpoint drives load balancer (nginx upstream health_check)
  - Unhealthy pod removed from rotation within 15s (k8s readinessProbe)
  - PodDisruptionBudget: never remove more than 20% of API pods simultaneously
```

### Graceful Degradation
```python
# If Redis is unavailable:
#   - Search proceeds without cache (latency increases but service stays up)
#   - Rate limiting is bypassed (acceptable for short outages)
#   - Log degraded_mode=true for alerting

# If ES is slow (>200ms):
#   - Serve stale cache results (increase TTL temporarily)
#   - Return partial results with warning header X-Result-Source: cache-stale
```

---

## 3. Security

### Authentication & Authorization
```
Prototype:  X-Tenant-ID header (no authentication — demo only)
Production: JWT RS256 (asymmetric keys; private key never leaves auth service)
            Token contents: { tenant_id, scopes: ["read", "write"], exp, iat }
            Token validation: check signature + exp + tenant_id against allowlist
            API keys: long-lived tokens for service-to-service; stored as PBKDF2 hashes
            mTLS: mutual TLS between API ↔ ES, API ↔ Redis
```

### Encryption
```
At rest:    Elasticsearch X-Pack encryption at rest (AES-256)
            Redis AOF persistence encrypted via filesystem encryption (LUKS / AWS EBS encryption)

In transit: TLS 1.3 on all external connections
            Internal cluster: ES transport layer TLS (X-Pack)
            Redis: TLS with certificate pinning

Key management: AWS KMS / HashiCorp Vault for key rotation
                ES index encryption keys rotated quarterly
```

### API Security
```
Input validation:    Pydantic enforces types; max field lengths prevent memory DoS
                     Content-Type validation; reject non-JSON bodies
Rate limiting:       Per-tenant (implemented); also add global IP-based rate limit
Request size:        nginx: client_max_body_size 5m (prevent large document DoS)
Security headers:    X-Content-Type-Options: nosniff
                     X-Frame-Options: DENY
                     Content-Security-Policy: default-src 'none'
                     Strict-Transport-Security: max-age=31536000
SQL/query injection: Not applicable (no SQL); ES query is built programmatically
                     User input passed as string value, never as ES DSL structure
SSRF:               No outbound HTTP from document content
Audit logging:       Every API call logged with: tenant_id, user_id, action, timestamp, IP
```

### Multi-Tenant Security Audit
```
Risk: Tenant data leakage via cache
Mitigation: Cache key always prefixed with tenant_id; verified in unit tests

Risk: Tenant A deleting Tenant B's documents
Mitigation: delete_document verifies _source.tenant_id before deletion

Risk: Privilege escalation via JWT manipulation
Mitigation: RS256 (public key verification); private key in HSM
```

---

## 4. Observability

### Metrics (Prometheus)
```
Application metrics (auto-instrumented by prometheus-fastapi-instrumentator):
  http_requests_total{method, endpoint, status}
  http_request_duration_seconds{method, endpoint, quantile}  ← P95 SLA tracking

Custom business metrics to add:
  search_cache_hit_rate{tenant_id}        ← cache effectiveness per tenant
  documents_indexed_total{tenant_id}      ← indexing throughput
  es_query_duration_ms{tenant_id}         ← ES-specific latency (excluding cache)
  circuit_breaker_state{name}             ← 0=closed, 1=half_open, 2=open
  rate_limit_rejections_total{tenant_id}  ← abuse detection

Elasticsearch metrics:
  es_cluster_health_status               ← alerting trigger
  es_index_docs_count{index}
  es_jvm_heap_used_percent{node}         ← GC pressure early warning
```

### Logging (structlog → JSON)
```json
// Every request produces a structured log line:
{
  "timestamp": "2026-05-04T10:30:00Z",
  "level": "info",
  "event": "search_executed",
  "tenant_id": "acme-corp",
  "request_id": "550e8400-...",
  "query": "financial report",
  "total": 247,
  "took_ms": 38,
  "cache_hit": false
}
```
Log routing: stdout → Fluentd/Logstash → Elasticsearch (separate logging cluster) → Kibana

### Distributed Tracing
```
Add OpenTelemetry SDK:
  pip install opentelemetry-sdk opentelemetry-instrumentation-fastapi

Trace: each request spawns a trace with child spans:
  api.request (root span)
  ├── middleware.auth
  ├── middleware.rate_limit
  ├── cache.get              ← add span attribute: cache.hit
  ├── elasticsearch.search   ← add span attributes: took_ms, total_hits
  └── cache.set

Export: OTLP → Jaeger (dev) or Tempo + Grafana (prod)
Sampling: 100% for errors; 1% for success (adjustable per tenant)
```

### Alerting (PagerDuty / Opsgenie)
```
Critical (page immediately):
  - ES cluster health = red > 1 minute
  - P95 search latency > 500ms for > 5 minutes
  - API error rate > 1% over 5 minutes
  - Circuit breaker OPEN for > 60 seconds

Warning (Slack notification):
  - ES cluster health = yellow
  - Cache hit rate < 50%
  - P99 latency > 1000ms
  - Any individual node heap > 75%
```

---

## 5. Performance Optimization

### Query Optimization
```
Current: multi_match with fuzziness=AUTO on all docs
Production tuning:

1. Field-level query caching:
   Add "doc_values": false to content field (saves disk; content not aggregated)
   
2. Shard request cache:
   ES caches aggregation results per shard (agg-heavy facets benefit)
   
3. Adaptive replica selection:
   elasticsearch_url routing=random → routing=adaptive_replica
   Routes each query to fastest available replica
   
4. Index warm-up:
   Pre-load frequently-searched indices into OS page cache on node startup
   
5. Query profiling:
   ES Profile API → identify slow query components
   Typical finding: fuzziness on 10M docs → switch to edge_ngram tokenizer for autocomplete
```

### Index Management
```
Zero-downtime reindex (alias pattern):
  1. Create new index docs_acme-corp_v2 with updated mapping
  2. Reindex from docs_acme-corp to docs_acme-corp_v2
  3. Atomic alias swap: docs_acme-corp → v2
  4. Delete old index

ILM policy for large tenants:
  Hot phase (0-7 days):    NVMe, 2 replicas, rollover at 50GB
  Warm phase (7-30 days):  HDD, 1 replica, force-merge to 1 segment
  Cold phase (30-365 days): Frozen index (searchable snapshots from S3)
  Delete phase (>365 days): Configurable per tenant SLA
```

---

## 6. Operations

### Deployment Strategy: Blue-Green

```
Step 1: Active stack is BLUE (serving 100% traffic)

Step 2: Deploy GREEN stack with new version
        → Same ES cluster (shared data store; stateless API only)
        → Run smoke tests against GREEN (direct port access)
        → Run integration tests against GREEN

Step 3: Traffic switch (nginx / k8s Service selector)
        # Kubernetes:
        kubectl patch service search-api -p '{"spec":{"selector":{"version":"green"}}}'
        # Nginx:
        nginx -s reload  # after updating upstream green block

Step 4: Monitor GREEN for 15 minutes (error rate, latency)
        → If metrics healthy: decommission BLUE
        → If degraded: kubectl patch back to BLUE (< 30 second rollback)

Zero-downtime guarantee:
  - No database migrations required (ES schema changes via reindex + alias)
  - API is stateless; both versions can serve same ES data simultaneously
  - Redis key format is versioned (add API version prefix if breaking change)
```

### Backup & Recovery
```
Elasticsearch snapshots:
  - Automated: every 6 hours to AWS S3 / GCS
  - Retention: 7 daily, 4 weekly, 12 monthly
  - Test restore: automated weekly restore test to staging cluster
  - RTO: < 2 hours for full cluster restore; < 10 minutes for single-tenant restore

Recovery runbook:
  1. Node failure: ES auto-relocates shards (5-10 minutes for 50GB shard)
  2. Index corruption: restore from latest snapshot + replay Redis Stream events
  3. Full cluster loss: restore snapshots → acceptable data loss = ≤6 hours
```

### Kubernetes Manifests (Production)
```yaml
# API Deployment
resources:
  requests: { cpu: "500m", memory: "512Mi" }
  limits:   { cpu: "2000m", memory: "1Gi" }

# HPA
metrics:
  - type: Resource
    resource: { name: cpu, target: { averageUtilization: 70 } }
minReplicas: 3
maxReplicas: 50

# PodDisruptionBudget
minAvailable: 2  # Always keep at least 2 API pods running
```

---

## 7. SLA: 99.95% Availability

**99.95% = 4.38 hours downtime/year = 22 minutes/month**

### Failure Budget Allocation

| Component | Target Availability | Tolerated Downtime/Month |
|---|---|---|
| Elasticsearch cluster | 99.99% | 4 min (multi-AZ, auto-shard recovery) |
| Redis | 99.99% | 4 min (Sentinel failover <30s) |
| API pods | 99.98% | 9 min (HPA + PDB + rolling update) |
| Load balancer | 99.99% | 4 min (managed service, e.g. AWS ALB) |
| **Composite** | **99.95%** | **22 min** |

### Availability Calculation
```
P(system available) = P(ES) × P(Redis) × P(API) × P(LB)
= 0.9999 × 0.9999 × 0.9998 × 0.9999
= 0.9995 ✓
```

### Key Availability Mechanisms
1. **Multi-AZ deployment**: ES nodes and API pods spread across 3 availability zones
2. **Circuit breaker**: Prevents cascade failure from propagating across components
3. **Health checks**: LB removes unhealthy pods within 15s; readinessProbe prevents traffic to unready pods
4. **Graceful degradation**: Redis failure → serve without cache (latency degrades, availability maintained)
5. **Chaos engineering**: Monthly chaos day — kill random ES node, Redis primary, API pods; verify auto-recovery

---

## 8. Cost Optimization

### Cache Hit Rate Tuning
```
Observation: 80% of searches are for the same ~1000 query patterns
Action: Increase cache TTL from 60s to 300s for read-heavy tenants
Impact: ES load reduced by 60%; directly reduces ES node count needed

Implementation: tenant-specific TTL via config:
  cache_ttl: { default: 60, read_heavy_tenant: 300, real_time_tenant: 10 }
```

### Elasticsearch Tiering
```
Hot tier (NVMe SSD):   Recent 7 days, active search
Warm tier (HDD):       7-90 days, occasional search
Cold tier (searchable snapshots from S3): 90+ days
Delete:                Per tenant SLA

Cost example (10M docs, 100GB index):
  Without tiering:  $800/month (10 × m6g.2xlarge)
  With ILM tiering: $200/month (2 hot + S3 for cold)
  Savings: 75%
```

### Spot/Preemptible Instances
```
Indexing workers:  100% spot (stateless; crash = messages stay in Kafka/Redis)
ES data nodes:     0% spot (data node crash triggers shard recovery I/O storm)
API pods:          50% spot (HPA ensures enough on-demand pods)
```
