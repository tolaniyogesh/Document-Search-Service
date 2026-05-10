"""
Seed script: generates and indexes sample documents across 3 tenants.
Usage: python scripts/seed_data.py [--count 100000]
"""
import asyncio
import argparse
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from faker import Faker
from elasticsearch import AsyncElasticsearch, helpers

from app.config import get_settings
from app.core.elasticsearch import create_es_client, ensure_tenant_index

fake = Faker()

TENANTS = ["acme-corp", "globex-inc", "initech"]
TAGS = ["finance", "legal", "hr", "engineering", "marketing", "operations", "strategy", "compliance"]
AUTHORS = [fake.name() for _ in range(20)]


def generate_document(tenant_id: str) -> dict:
    from datetime import datetime, timezone
    return {
        "title": fake.catch_phrase(),
        "content": " ".join(fake.paragraphs(nb=5)),
        "tenant_id": tenant_id,
        "indexed_at": datetime.now(timezone.utc).isoformat(),
        "metadata": {
            "author": fake.random_element(AUTHORS),
            "tags": fake.random_elements(TAGS, length=fake.random_int(1, 4), unique=True),
            "created_at": fake.date_time_between(start_date="-2y").isoformat(),
        },
    }


async def seed(count: int) -> None:
    settings = get_settings()
    es = create_es_client(settings)

    try:
        for tenant_id in TENANTS:
            await ensure_tenant_index(tenant_id, es, settings)

        per_tenant = count // len(TENANTS)
        print(f"Seeding {per_tenant} docs per tenant ({len(TENANTS)} tenants = {per_tenant * len(TENANTS)} total)")

        for tenant_id in TENANTS:
            index_name = settings.index_name(tenant_id)

            def gen_actions(tid=tenant_id, idx=index_name):
                for _ in range(per_tenant):
                    doc = generate_document(tid)
                    yield {"_index": idx, "_source": doc}

            successes, errors = 0, 0
            async for ok, result in helpers.async_streaming_bulk(
                es,
                gen_actions(),
                chunk_size=500,
                raise_on_error=False,
            ):
                if ok:
                    successes += 1
                else:
                    errors += 1

            print(f"  {tenant_id}: {successes} indexed, {errors} errors")

        print("Seeding complete. Waiting for index refresh...")
        await asyncio.sleep(2)
        print("Done.")
    finally:
        await es.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=10_000, help="Total number of documents to seed")
    args = parser.parse_args()
    asyncio.run(seed(args.count))
