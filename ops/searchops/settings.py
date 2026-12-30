"""Settings for the Python side, all from the environment. Defaults match docker-compose.yml."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    database_url: str
    reader_url: str
    proposer_url: str
    opensearch_url: str
    opensearch_auth: tuple[str, str] | None
    kafka: str
    kafka_security: str
    namespace: str
    catalog_url: str
    indexer_url: str
    search_url: str
    admin_token: str
    index_definition: Path
    model_provider: str
    model_id: str
    model_url: str

    @property
    def kafka_client(self) -> dict:
        return {"bootstrap_servers": self.kafka.split(","), "security_protocol": self.kafka_security}

    @property
    def read_alias(self) -> str:
        return f"{self.namespace}products"

    @property
    def write_alias(self) -> str:
        return f"{self.namespace}products-write"

    @property
    def changes_topic(self) -> str:
        return f"{self.namespace}catalog.changes"

    @property
    def dead_letter_topic(self) -> str:
        return f"{self.namespace}catalog.dlq"

    @property
    def consumer_group(self) -> str:
        return f"{self.namespace}indexer"


def _from_env() -> Settings:
    env = os.environ.get
    host = env("DATABASE_HOST", "localhost:5432")
    name = env("DATABASE_NAME", "searchops")
    user = env("DATABASE_USER", "searchops")
    password = env("DATABASE_PASSWORD", "searchops")
    os_user = env("OPENSEARCH_USER", "")
    return Settings(
        database_url=f"postgresql://{user}:{password}@{host}/{name}",
        reader_url=f"postgresql://searchops_reader:{env('READER_PASSWORD', 'reader')}@{host}/{name}",
        proposer_url=f"postgresql://searchops_proposer:{env('PROPOSER_PASSWORD', 'proposer')}@{host}/{name}",
        opensearch_url=env("OPENSEARCH_URL", "http://localhost:9200"),
        opensearch_auth=(os_user, env("OPENSEARCH_PASSWORD", "")) if os_user else None,
        kafka=env("KAFKA_BOOTSTRAP", "localhost:9092"),
        kafka_security=env("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT"),
        namespace=env("SEARCHOPS_NAMESPACE", ""),
        catalog_url=env("CATALOG_URL", "http://localhost:8081"),
        indexer_url=env("INDEXER_URL", "http://localhost:8082"),
        search_url=env("SEARCH_URL", "http://localhost:8083"),
        admin_token=env("ADMIN_TOKEN", "dev-admin"),
        index_definition=Path(env("INDEX_DEFINITION", str(REPO / "platform/src/main/resources/index/products.json"))),
        model_provider=env("MODEL_PROVIDER", "local"),
        model_id=env("MODEL_ID", ""),
        model_url=env("MODEL_URL", "http://localhost:8080"),
    )


@lru_cache
def settings() -> Settings:
    return _from_env()
