"""
Load test for the Document Search Service.
Usage:
  locust -f tests/load/locustfile.py --headless -u 1000 -r 50 --run-time 120s \
         --host http://localhost:8000

Benchmark targets:
  - P95 search latency < 500ms
  - RPS sustained > 1000
"""
import random
import string
from locust import HttpUser, task, between


TENANT_IDS = ["acme-corp", "globex-inc", "initech"]
SEARCH_TERMS = [
    "financial report", "quarterly earnings", "product roadmap",
    "engineering design", "compliance audit", "strategy document",
    "marketing campaign", "operations review", "legal analysis",
    "human resources", "budget forecast", "risk assessment",
]
INDEXED_DOC_IDS: list[str] = []  # populated at runtime


def random_tenant() -> str:
    return random.choice(TENANT_IDS)


class SearchUser(HttpUser):
    wait_time = between(0.05, 0.2)  # 5–200ms think time → ~1000 RPS at 1000 users

    def on_start(self):
        self.tenant = random_tenant()
        self.headers = {"X-Tenant-ID": self.tenant}

    @task(8)
    def search(self):
        q = random.choice(SEARCH_TERMS)
        with self.client.get(
            "/search",
            params={"q": q, "page": 1, "size": 10},
            headers=self.headers,
            name="/search",
            catch_response=True,
        ) as resp:
            if resp.elapsed.total_seconds() > 0.5:
                resp.failure(f"P95 breach: {resp.elapsed.total_seconds():.3f}s")
            elif resp.status_code == 200:
                resp.success()

    @task(1)
    def index_document(self):
        payload = {
            "title": "Load Test Doc " + "".join(random.choices(string.ascii_lowercase, k=8)),
            "content": " ".join(random.choices(SEARCH_TERMS, k=20)),
            "metadata": {"author": "locust", "tags": ["load-test"]},
        }
        with self.client.post(
            "/documents",
            json=payload,
            headers=self.headers,
            name="/documents [POST]",
            catch_response=True,
        ) as resp:
            if resp.status_code in (200, 202):
                body = resp.json()
                if "id" in body:
                    INDEXED_DOC_IDS.append(body["id"])
                resp.success()
            else:
                resp.failure(f"status={resp.status_code}")

    @task(1)
    def get_document(self):
        if not INDEXED_DOC_IDS:
            return
        doc_id = random.choice(INDEXED_DOC_IDS)
        self.client.get(
            f"/documents/{doc_id}",
            headers=self.headers,
            name="/documents/{id} [GET]",
        )

    @task(1)
    def health_check(self):
        self.client.get("/health", name="/health")
