"""An isolated copy of the platform that failures can be injected into, and put right again.

    python -m searchops.evaluation.environment    creates it with 20,000 products

`reset` brings back the same healthy starting point before every case: same products, same index
contents, default settings, empty queues, counters at zero.
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import time
from pathlib import Path

os.environ.setdefault("SEARCHOPS_NAMESPACE", "eval-")
os.environ.setdefault("DATABASE_NAME", "searchops_eval")
os.environ.setdefault("CATALOG_URL", "http://localhost:9081")
os.environ.setdefault("INDEXER_URL", "http://localhost:9082")
os.environ.setdefault("SEARCH_URL", "http://localhost:9083")

import httpx
import psycopg
from kafka import KafkaAdminClient, KafkaConsumer, KafkaProducer, TopicPartition

from searchops import baselines, database, observe
from searchops.data.generate import load, make_product, sku_of
from searchops.opensearch import OpenSearch
from searchops.settings import REPO, settings

PRODUCTS = 20_000
SEED = 21
GOLDEN = "eval-golden"
HALF_BUILT = "eval-half-built"
COMPOSE = ["docker", "compose", "-f", str(REPO / "docker-compose.eval.yml")]


def _compose(*args: str) -> None:
    subprocess.run([*COMPOSE, *args], check=True, capture_output=True)


def _wait(condition, seconds: float, what: str) -> None:
    deadline = time.time() + seconds
    while not condition():
        if time.time() > deadline:
            raise TimeoutError(f"gave up waiting for {what} after {seconds:.0f}s")
        time.sleep(0.1)


class Environment:
    def __init__(self):
        config = settings()
        if not config.namespace:
            raise RuntimeError("refusing to run failures against the main environment")
        self.config = config
        self.search = OpenSearch()
        self.http = httpx.Client(timeout=60, headers={"X-Admin-Token": config.admin_token})
        self.producer = KafkaProducer(**config.kafka_client)
        self.admin = KafkaAdminClient(**config.kafka_client)
        self.frozen: set[str] = set()
        self.extra_indexes: list[str] = []
        self.index = self.search.alias_target(config.write_alias)

    # --- Creating it once -------------------------------------------------------------------------

    @classmethod
    def create(cls) -> Environment:
        config = settings()
        admin_url = config.database_url.rsplit("/", 1)[0] + "/postgres"
        _compose("down")
        with psycopg.connect(admin_url, autocommit=True) as db:
            db.execute("DROP DATABASE IF EXISTS searchops_eval WITH (FORCE)")
            db.execute("CREATE DATABASE searchops_eval")
        with psycopg.connect(config.database_url, autocommit=True) as db:
            db.execute((REPO / "db/schema.sql").read_text())
        search = OpenSearch()
        search.call("DELETE", "/eval-*", missing_ok=True)
        admin = KafkaAdminClient(**config.kafka_client)
        topics = [t for t in (config.changes_topic, config.dead_letter_topic) if t in admin.list_topics()]
        if topics:
            admin.delete_topics(topics)
            time.sleep(2)
        admin.close()

        load(PRODUCTS, SEED, workers=1)
        with psycopg.connect(config.database_url, autocommit=True) as db:
            # An established catalogue: varied version numbers, and nothing changed in the last day.
            db.execute(
                "UPDATE products SET version = 50 + abs(hashtext(sku)) % 200, updated_at = now() - interval '3 days'"
            )
            db.execute("CREATE TABLE products_golden AS SELECT * FROM products")
        _compose("up", "-d")
        for url in (config.catalog_url, config.indexer_url, config.search_url):
            _wait(lambda url=url: _healthy(url), 90, url)
        httpx.post(
            f"{config.catalog_url}/admin/backfill", headers={"X-Admin-Token": config.admin_token}
        ).raise_for_status()
        _wait(lambda: search.count(config.write_alias) == PRODUCTS, 120, "the first load")

        first = search.alias_target(config.write_alias)
        search.call("PUT", f"/{first}/_settings", {"index.blocks.write": True})
        search.call("PUT", f"/{first}/_clone/{GOLDEN}", {})
        search.call("PUT", f"/{first}/_clone/{HALF_BUILT}", {"settings": {"index.blocks.write": None}})
        search.call(
            "POST",
            f"/{HALF_BUILT}/_delete_by_query?refresh=true",
            {"query": {"terms": {"supplier": [f"SUP-{n:03d}" for n in range(1, 41, 2)]}}},
        )
        environment = cls()
        environment.reset()
        baselines.record()
        with psycopg.connect(config.database_url, autocommit=True) as db:
            db.execute("CREATE TABLE relevance_golden AS SELECT * FROM relevance_baseline")
        return environment

    # --- Resetting it before every case -------------------------------------------------------------

    def reset(self) -> None:
        for service in self.frozen:
            self._docker("unpause", service)
            self._docker("restart", service)
        for service, url in (("catalog", self.config.catalog_url), ("indexer", self.config.indexer_url)):
            if not _healthy(url):
                self._docker("restart", service)
        self.frozen.clear()
        self.unblock_index()
        with database.connect("admin") as db:
            db.execute("TRUNCATE outbox, outbox_parked, products_history, config_history")
            defaults = _default_config()
            for key, value in defaults.items():
                db.execute(
                    "UPDATE runtime_config SET value = %s, version = 1, changed_by = 'setup', changed_at = now() - interval '3 days' WHERE key = %s",
                    (json.dumps(value), key),
                )
            db.execute("UPDATE config_history SET known_good = true")
        for url in (self.config.catalog_url, self.config.indexer_url, self.config.search_url):
            _wait(lambda url=url: _healthy(url), 60, url)
        # The old index has to swallow what is still queued before it is thrown away.
        _wait(lambda: observe._consumer_lag()["events_waiting"] == 0, 60, "the queue to drain")

        fresh = f"eval-products-{time.time_ns() // 1_000_000}"
        self.search.call("PUT", f"/{GOLDEN}/_clone/{fresh}", {"settings": {"index.blocks.write": None}})
        self.search.call(
            "GET", f"/_cluster/health/{fresh}?wait_for_status=yellow&wait_for_no_initializing_shards=true&timeout=30s"
        )
        self.search.point_alias(self.config.write_alias, fresh, write=True)
        self.search.point_alias(self.config.read_alias, fresh)
        old, self.index = self.index, fresh
        for name in [old, *self.extra_indexes]:
            if name and name not in (GOLDEN, HALF_BUILT, fresh):
                self.search.call("DELETE", f"/{name}", missing_ok=True)
        self.extra_indexes.clear()
        with database.connect("admin") as db:
            db.execute("TRUNCATE products")
            db.execute("INSERT INTO products SELECT * FROM products_golden")
            db.execute("ANALYZE products")
        dead = TopicPartition(self.config.dead_letter_topic, 0)
        end = self._end_offsets([dead])[dead]
        if end:
            self.admin.delete_records({dead: end})
        for url in (self.config.catalog_url, self.config.indexer_url, self.config.search_url):
            self.http.post(f"{url}/admin/reset-stats").raise_for_status()

    def settle(self, quiet: float = 1.2, limit: float = 15) -> None:
        """Waits until nothing moves any more: either all caught up, or stuck."""
        last, since, deadline = None, time.time(), time.time() + limit
        while time.time() < deadline:
            waiting = database.row("SELECT count(*) AS n FROM outbox")["n"]
            state = (waiting, observe._consumer_lag()["events_waiting"], _counters(self.config.indexer_url))
            if state != last:
                last, since = state, time.time()
            elif time.time() - since > quiet:
                break
            time.sleep(0.25)
        # Refreshing a blocked index is allowed. The case where it is not does not matter here.
        self.search.call("POST", f"/{self.index}/_refresh")

    # --- Ordinary writes, through the same API a merchant would use -----------------------------------

    def pick_products(self, rng: random.Random, count: int, supplier: str | None = None) -> list[dict]:
        """Products that nothing in this case has touched yet."""
        where = "AND doc->>'supplier' = %s" if supplier else "AND %s::text IS NULL"
        found = database.rows(
            f"SELECT sku, doc FROM products WHERE NOT deleted AND updated_at < now() - interval '1 day' {where} ORDER BY sku",
            supplier,
        )
        return [dict(p["doc"]) for p in rng.sample(found, min(count, len(found)))]

    def write(self, upserts: list[dict] | None = None, deletes: list[str] | None = None) -> None:
        self.http.post(
            f"{self.config.catalog_url}/products/bulk", json={"upserts": upserts or [], "deletes": deletes or []}
        ).raise_for_status()

    def new_products(self, rng: random.Random, count: int, supplier: str) -> list[dict]:
        first = PRODUCTS + rng.randint(1, 9) * 100_000
        return [make_product(first + n, rng) | {"supplier": supplier} for n in range(count)]

    def copies(self, products: list[dict]) -> list[dict]:
        first = PRODUCTS + 5_000_000
        return [p | {"sku": sku_of(first + n)} for n, p in enumerate(products)]

    # --- Reaching past the front door -----------------------------------------------------------------

    def change_config(self, key: str, values: dict, who: str) -> None:
        with database.connect("admin") as db:
            if not db.execute("SELECT 1 FROM config_history WHERE key = %s", (key,)).fetchone():
                db.execute(
                    """INSERT INTO config_history (key, version, value, changed_by, changed_at)
                              SELECT key, version, value, changed_by, changed_at FROM runtime_config WHERE key = %s""",
                    (key,),
                )
            db.execute(
                """UPDATE runtime_config SET value = value || %s, version = version + 1, changed_by = %s, changed_at = now()
                          WHERE key = %s""",
                (json.dumps(values), who, key),
            )

    def let_config_settle(self) -> None:
        time.sleep(1.1)  # the services poll twice a second

    def publish_raw(self, events: list[bytes]) -> None:
        for event in events:
            self.producer.send(self.config.changes_topic, event)
        self.producer.flush()

    def republish_old_events(self, rng: random.Random, count: int) -> None:
        """A harmless redelivery: events the index has seen already."""
        with database.connect("admin") as db:
            old = db.execute(
                "SELECT sku, version, doc FROM products_golden ORDER BY sku OFFSET %s LIMIT %s",
                (rng.randint(0, PRODUCTS - 100), count),
            ).fetchall()
        self.publish_raw(
            [
                json.dumps({"sku": p["sku"], "version": p["version"], "op": "upsert", "doc": p["doc"]}).encode()
                for p in old
            ]
        )

    def edit_without_outbox(self, products: list[dict]) -> list[dict]:
        events = []
        with database.connect("admin") as db:
            for product in products:
                changed = product | {"price": round(product["price"] * 1.07, 2)}
                version = db.execute(
                    "UPDATE products SET doc = %s, version = version + 1, updated_at = now() WHERE sku = %s RETURNING version",
                    (json.dumps(changed), product["sku"]),
                ).fetchone()["version"]
                events.append({"sku": product["sku"], "version": version, "op": "upsert", "doc": changed})
        return events

    def import_with_outbox(self, product: dict) -> None:
        """What a bulk importer does: it writes the product and the event itself, in one transaction."""
        with database.connect("admin") as db:
            db.execute(
                """WITH saved AS (UPDATE products SET doc = %s, version = version + 1, updated_at = now()
                              WHERE sku = %s RETURNING sku, version, doc)
                          INSERT INTO outbox (sku, version, op, doc) SELECT sku, version, 'upsert', doc FROM saved""",
                (json.dumps(product), product["sku"]),
            )

    def set_source_versions(self, skus: list[str], version: int) -> None:
        with database.connect("admin") as db:
            db.execute("UPDATE products SET version = %s WHERE sku = ANY(%s)", (version, skus))

    def raise_index_versions(self, skus: list[str], version: int) -> None:
        found = self.search.call("POST", f"/{self.index}/_mget", {"ids": skus})["docs"]
        lines = []
        for doc in found:
            lines += [
                json.dumps(
                    {"index": {"_index": self.index, "_id": doc["_id"], "version": version, "version_type": "external"}}
                ),
                json.dumps(doc["_source"]),
            ]
        response = self.search._http.post(
            "/_bulk", content="\n".join(lines) + "\n", headers={"Content-Type": "application/x-ndjson"}
        )
        assert not response.json()["errors"], response.text[:300]

    def delete_rows(self, skus: list[str]) -> None:
        with database.connect("admin") as db:
            db.execute("DELETE FROM products WHERE sku = ANY(%s)", (skus,))

    def block_index(self, block: str) -> None:
        self.search.call("PUT", f"/{self.index}/_settings", {f"index.blocks.{block}": True})

    def unblock_index(self) -> None:
        # A blocked index only accepts a request that lifts one block and does nothing else.
        for block in ("read_only_allow_delete", "write"):
            self.search.call("PUT", f"/{self.index}/_settings", {f"index.blocks.{block}": None})

    def serve_reads_from(self, which: str, rng: random.Random | None = None) -> None:
        source = {"yesterday": GOLDEN, "half_built": HALF_BUILT}[which]
        name = f"eval-products-{which.replace('_', '-')}-{time.time_ns() // 1_000_000}"
        if which == "half_built":
            self.search.call("PUT", f"/{source}/_settings", {"index.blocks.write": True})
        self.search.call(
            "PUT",
            f"/{source}/_clone/{name.replace('yesterday', 'v0').replace('half-built', 'v2')}",
            {"settings": {"index.blocks.write": None}},
        )
        name = name.replace("yesterday", "v0").replace("half-built", "v2")
        self.extra_indexes.append(name)
        self.search.point_alias(self.config.read_alias, name)

    def change_analysis(self, analysis: dict) -> None:
        self.settle()
        self.search.call("POST", f"/{self.index}/_close")
        self.search.call("PUT", f"/{self.index}/_settings", {"analysis": analysis})
        self.search.call("POST", f"/{self.index}/_open")
        self.search.call("GET", f"/_cluster/health/{self.index}?wait_for_status=yellow&timeout=30s")

    def reembed_part(self, version: str, share: float, rng: random.Random) -> None:
        """Re-sends part of the catalogue through an indexer set to another embedding version."""
        self.change_config("indexer", {"embedding_version": version}, "nightly-job")
        self.let_config_settle()
        suppliers = [f"SUP-{n:03d}" for n in range(1, 41)]
        chosen = rng.sample(suppliers, round(len(suppliers) * share))
        with database.connect("admin") as db:
            db.execute(
                """WITH bumped AS (UPDATE products SET version = version + 1
                              WHERE doc->>'supplier' = ANY(%s) AND NOT deleted RETURNING sku, version, doc)
                          INSERT INTO outbox (sku, version, op, doc) SELECT sku, version, 'upsert', doc FROM bumped""",
                (chosen,),
            )
        self.settle(limit=40)

    def freeze(self, service: str) -> None:
        self._docker("pause", service)
        self.frozen.add(service)

    def restart(self, service: str) -> None:
        if service in self.frozen:
            self._docker("unpause", service)
            self.frozen.discard(service)
        self._docker("restart", service)

    def _docker(self, command: str, service: str) -> None:
        extra = ["-t", "3"] if command == "restart" else []
        subprocess.run(
            ["docker", command, *extra, f"searchops-eval-{service}-1"], check=command != "unpause", capture_output=True
        )

    def _end_offsets(self, partitions):
        consumer = KafkaConsumer(**self.config.kafka_client)
        try:
            return consumer.end_offsets(partitions)
        finally:
            consumer.close()


def _healthy(url: str) -> bool:
    try:
        return httpx.get(f"{url}/health", timeout=1).is_success
    except httpx.HTTPError:
        return False


def _counters(url: str) -> dict | None:
    try:
        return httpx.get(f"{url}/stats", timeout=1).json()["counters"]
    except httpx.HTTPError:
        return None


def _default_config() -> dict:
    return json.loads((Path(__file__).parent / "default_config.json").read_text())


if __name__ == "__main__":
    started = time.time()
    Environment.create()
    print(f"evaluation environment ready with {PRODUCTS:,} products in {time.time() - started:.0f}s")
