# API Sample Requests

All examples use `curl`. Replace `localhost:8000` with your deployment host.

For the demo, authentication is header-based (`X-Tenant-ID`).  
In production, use `Authorization: Bearer {JWT}` with tenant_id encoded in the token.

---

## Generate a Demo JWT (for local testing)

```python
import jwt
token = jwt.encode({"tenant_id": "acme-corp", "exp": 9999999999}, "dev-secret-change-in-production", algorithm="HS256")
print(token)
```

---

## 1. Health Check

```bash
curl -s http://localhost:8000/health | python3 -m json.tool
```

Expected response:
```json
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

## 2. Index a Document

```bash
curl -s -X POST http://localhost:8000/documents \
  -H "X-Tenant-ID: acme-corp" \
  -H "Content-Type: application/json" \
  -d '{
    "title": "Q3 2026 Financial Report",
    "content": "Revenue grew 23% year-over-year driven by strong enterprise segment performance. Operating margin improved by 3 percentage points to 28%.",
    "metadata": {
      "author": "Jane Smith",
      "tags": ["finance", "quarterly", "2026"],
      "created_at": "2026-04-30"
    }
  }' | python3 -m json.tool
```

Expected response (202 Accepted):
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "tenant_id": "acme-corp",
  "status": "indexed",
  "indexed_at": "2026-05-04T10:30:00Z"
}
```

---

## 3. Search Documents (Full-Text + Fuzzy)

```bash
# Note: "financal" is a deliberate typo — fuzziness=AUTO corrects it
curl -s "http://localhost:8000/search?q=financal+report&page=1&size=5" \
  -H "X-Tenant-ID: acme-corp" | python3 -m json.tool
```

Expected response:
```json
{
  "query": "financal report",
  "total": 247,
  "page": 1,
  "size": 5,
  "took_ms": 42,
  "cache_hit": false,
  "hits": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "score": 4.82,
      "title": "Q3 2026 Financial Report",
      "highlight": {
        "title": ["Q3 2026 <em>Financial</em> <em>Report</em>"],
        "content": ["Revenue grew 23%... strong enterprise segment <em>performance</em>"]
      },
      "metadata": {
        "author": "Jane Smith",
        "tags": ["finance", "quarterly", "2026"]
      }
    }
  ],
  "facets": {
    "tags": [
      {"key": "finance", "count": 145},
      {"key": "quarterly", "count": 89},
      {"key": "2026", "count": 67}
    ],
    "authors": [
      {"key": "Jane Smith", "count": 23},
      {"key": "John Doe", "count": 18}
    ]
  }
}
```

---

## 4. Search with Facet Filters

```bash
# Filter by tag AND author
curl -s "http://localhost:8000/search?q=strategy&tags=finance,quarterly&author=Jane+Smith" \
  -H "X-Tenant-ID: acme-corp" | python3 -m json.tool
```

---

## 5. Second Search (Cache Hit)

```bash
# Run the same query twice — second response has cache_hit: true and took_ms ≈ 1
curl -s "http://localhost:8000/search?q=financial+report" \
  -H "X-Tenant-ID: acme-corp" | python3 -m json.tool
```

---

## 6. Retrieve Document by ID

```bash
DOC_ID="550e8400-e29b-41d4-a716-446655440000"

curl -s "http://localhost:8000/documents/${DOC_ID}" \
  -H "X-Tenant-ID: acme-corp" | python3 -m json.tool
```

Expected response:
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "tenant_id": "acme-corp",
  "title": "Q3 2026 Financial Report",
  "content": "Revenue grew 23% year-over-year...",
  "metadata": { "author": "Jane Smith", "tags": ["finance", "quarterly"] },
  "indexed_at": "2026-05-04T10:30:00Z"
}
```

---

## 7. Delete a Document

```bash
DOC_ID="550e8400-e29b-41d4-a716-446655440000"

curl -s -X DELETE "http://localhost:8000/documents/${DOC_ID}" \
  -H "X-Tenant-ID: acme-corp" | python3 -m json.tool
```

Expected response:
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "deleted"
}
```

---

## 8. Tenant Isolation Verification

```bash
# Index a document as globex-inc
curl -s -X POST http://localhost:8000/documents \
  -H "X-Tenant-ID: globex-inc" \
  -H "Content-Type: application/json" \
  -d '{"title": "Globex Secret Doc", "content": "Confidential globex information"}' \
  | python3 -m json.tool

# Try to retrieve it as acme-corp → expect 404
curl -s "http://localhost:8000/documents/${GLOBEX_DOC_ID}" \
  -H "X-Tenant-ID: acme-corp"
# Response: {"detail": "Document not found"}

# Search as acme-corp → Globex doc never appears
curl -s "http://localhost:8000/search?q=globex+confidential" \
  -H "X-Tenant-ID: acme-corp"
# Response: {"total": 0, "hits": []}
```

---

## 9. Rate Limit Demonstration

```bash
# Send 200 rapid requests — after 100/second, 429 responses appear
for i in $(seq 1 200); do
  curl -s -o /dev/null -w "%{http_code}\n" \
    "http://localhost:8000/search?q=test" \
    -H "X-Tenant-ID: acme-corp"
done | sort | uniq -c
# Expected: ~100 × "200", ~100 × "429"
```

---

## 10. Prometheus Metrics

```bash
curl -s http://localhost:8000/metrics | grep http_request_duration
```

---

## Load Test

```bash
# Requires: pip install locust
locust -f tests/load/locustfile.py \
  --headless \
  --users 1000 \
  --spawn-rate 50 \
  --run-time 120s \
  --host http://localhost:8000 \
  --html load_test_report.html
```
