# SearchOps

Product search that stays in step with its catalogue, and agents that work out why when it doesn't.

This repository is being built in the open. The indexing and search side works today. The agents,
the approval flow, the console and the measured results are on the way.

## What works now

- A catalogue service in Java that writes each product change and its event in one database transaction.
- A relay that moves those events to Kafka, and an indexer that writes them to OpenSearch in bulk.
  Every write carries the catalogue's own version number, so late or repeated events cannot overwrite
  newer data.
- Hybrid search: BM25 and vector search run side by side and their scores are merged.
- A generator that makes 2 million synthetic products from a seed.

## Try it

You need Docker, Java 21, Maven and Python 3.11 or newer.

```bash
docker compose up -d --build
pip install -e "ops[dev]"
python -m searchops.data.generate --count 200000
curl -X POST -H "X-Admin-Token: dev-admin" localhost:8081/admin/backfill
curl "localhost:8083/search?q=red+couch"
```
