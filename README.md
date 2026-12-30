# SearchOps

Product search that stays in step with its catalogue, and a team of agents that works out why when it doesn't.

SearchOps has two halves:

- **A search platform.** Product changes flow from PostgreSQL through Kafka into OpenSearch. Every write
  carries the catalogue's own version number, so a late or repeated event can never overwrite newer data.
  Search combines word matching with vectors.
- **An operations team.** A supervisor agent sends specialists to investigate a reported problem over MCP.
  They name one root cause, propose a fix from a fixed list, and stop. A person approves it. Then the
  platform applies it, measures search quality, and takes it back if quality fell.

## Measured results

All numbers come from one machine, a cloud VM with 4 cores (Intel Xeon, 2.3 GHz) and 16 GB of memory that also
ran PostgreSQL, Kafka and OpenSearch. The products are synthetic. The raw output is in `results/`.

**Not finished yet.** The final indexing benchmark and the 220-case diagnosis test still have to run. Their raw output and
a summary will be added here when they have, whatever they show.

## Run it

You need Docker with about 8 GB of memory, and Python 3.11 or newer.

```bash
docker compose up -d --build                         # platform, MCP servers, console
pip install -e "ops[dev]"
python -m searchops.data.generate --count 200000     # synthetic products, about 2 seconds
curl -X POST -H "X-Admin-Token: dev-admin" localhost:8081/admin/backfill
curl "localhost:8083/search?q=red+couch"
python -m searchops.baselines                        # remember what normal search quality is
```

Then open the console at <http://localhost:5173>.

The agents need a language model. Any OpenAI-compatible server works if it supports JSON-schema output:

```bash
# A local model on the CPU, 2.5 GB. This is the one the diagnosis test uses.
docker model pull ai/qwen3:4b-instruct-2507-q4_K_M      # or any other GGUF file
MODEL_DIR=/path/to/models MODEL_FILE=qwen3-4b.gguf docker compose --profile model up -d

# Or a server you already have
MODEL_URL=http://host.docker.internal:8000 MODEL_ID=my-model docker compose up -d
```

`MODEL_PROVIDER=bedrock` with a `MODEL_ID` switches to Amazon Bedrock. That path is written but has not been run yet.

Break something and watch:

```bash
curl -X PUT -H 'Content-Type: application/json' localhost:9200/products-write/_settings \
     -d '{"index.blocks.write": true}'
```

Change a few products, report "changes do not show up" in the console, and an investigation starts.

## How it works

```mermaid
flowchart LR
  subgraph platform [Search platform, Java]
    API[Catalogue API] -->|one transaction| DB[(PostgreSQL<br>products + outbox)]
    DB --> Relay --> K[[Kafka]] --> Indexer --> OS[(OpenSearch)]
    Indexer -.->|refused for good| DLQ[[Dead letters]]
    OS --> Search[Search API]
  end
  subgraph team [Agents, Python]
    Sup[Supervisor] --> I[Indexing] & Q[Data quality] & R[Relevance]
    Sup --> Rem[Remediation]
  end
  I & Q & R & Rem -->|MCP, one signed token each| MCP[MCP servers<br>read-only tools]
  MCP --> platform
  Rem -->|proposes| P[(Proposals)]
  Person -->|approves| Control[Control plane] --> platform
  P --> Control
```

### Indexing that cannot go backwards

- A product change and its event are saved in one database transaction (the outbox pattern), so neither can
  exist without the other.
- The relay reads the outbox in order and publishes to Kafka, keyed by product.
- The indexer writes in bulk with OpenSearch's external versioning. The version comes from the catalogue row. A write
  with an old version is refused by the index itself, so replays and reordering are harmless.
- A delete is written as a small tombstone that keeps its version. Without that, a late update could bring a
  deleted product back.
- Search reads through one alias and the indexer writes through another. That makes a rebuild with zero downtime
  possible: fill a new index, then move the read alias.

### Hybrid search

- Word matching is BM25 over title, brand, category and description, with synonyms applied to the query.
- Vectors are 64 bytes per product. They come from a static embedding table that was distilled from a larger
  model (`ml/distill_embeddings.py`), so the indexer needs no GPU and no model server.
- Both result lists are scaled to the same range and added with weights. The weights, field boosts and filters
  are live settings with a history.

### Agents with separate duties

| Agent | Can call | Cannot |
|---|---|---|
| Supervisor | the dashboard, the three specialists | see raw tools |
| Indexing | pipeline counters, index state, dead letters, settings history | see supplier data or rankings |
| Data quality | supplier feeds, samples of changes | see the pipeline |
| Relevance | quality scores, search settings, query analysis, vector versions | see supplier data |
| Remediation | the runbook, a preview of each fix, `propose_fix` | apply anything |

The MCP servers check the caller's token on every call, not the prompt. A refused call is logged. The tools
connect to the database with a role that can only read, and `propose_fix` uses a role that can only add
proposals. There is no tool that changes the platform.

### Fixes that a person decides

1. The remediation agent picks from [nine fixes](ops/searchops/control/fixes.py) and has to preview its choice.
2. The proposal waits in the console with its preview and the agents' evidence.
3. A person approves or rejects it by name. Only one decision can win.
4. The control plane applies each step and keeps what it needs to undo it.
5. If the fix can touch ranking, search quality is measured before and after. A drop of more than 0.01 NDCG
   undoes the fix without asking.
6. Every step lands in an audit table whose rows are chained by hash, so an edited row is detectable.

## How the diagnosis test works

[`failures.py`](ops/searchops/evaluation/failures.py) breaks a running copy of the platform in 36 ways: 18 root causes with
two mechanisms each. Containers are frozen, rows are deleted, aliases are moved. No tool output is faked.

- The agents and the rules were developed against mechanism A only, with their own random seeds. Mechanism B stayed
  unseen until the scored run.
- The scored set has 200 failures, half of them mechanism B, plus 20 cases where nothing is wrong.
- Every case has harmless noise on top: small setting changes, a few dead letters, a supplier on sale.
- The agents get one sentence from a user, such as "Click-through on search results fell this morning". In a quarter
  of the cases the sentence says nothing useful. The label never leaves the injector.
- The prompts and tool texts are frozen in a commit before the scored run, and each case ran once.
- [A baseline](ops/searchops/evaluation/rules.py) of plain if-statements sees the same measurements.

Repeat it:

```bash
python -m searchops.evaluation.environment                       # an isolated copy with 20,000 products
python -m searchops.evaluation.run --set test --who rules agents --fix
python -m searchops.evaluation.score results/root-cause-test.jsonl
```

## Known limits

- **Synthetic data.** Products and search judgements come from the same generator. They show that the ranking works and
  notice when it breaks. They say nothing about how real shoppers would rate it.
- **One author.** The same person wrote the failures, the tools and the prompts. Real incidents are messier, and
  can have two causes at once.
- **The tools do part of the work.** They mark values outside their normal range with "!". The agents decide what
  the marks mean together.
- **One small machine.** There is a single node of everything, no replicas and no network between them. A cluster would behave
  differently.
- **AWS is code only.** [`infra/`](infra) describes the same system with RDS, MSK, OpenSearch Service and ECS. It is
  tested by synthesising the template. It has not been deployed.
- **Local security.** The default secrets are for a laptop. Set `ADMIN_TOKEN`, `OPERATOR_TOKEN` and `MCP_SECRET`, and
  put an identity provider in front of the console anywhere else.

## Repository

| Folder | What is in it |
|---|---|
| [`platform/`](platform) | Java 21: catalogue service with the relay, indexer, search API |
| [`ops/`](ops) | Python: MCP servers, agents, control plane, data generator, evaluation |
| [`console/`](console) | React: incidents, approvals, search, audit trail |
| [`infra/`](infra) | AWS CDK stack |
| [`ml/`](ml) | How the embedding table was made |
| [`db/`](db) | Database schema, roles and the audit functions |

```bash
cd platform && mvn package          # Java tests
cd ops && pytest -m "not live"      # Python tests that need nothing running
cd ops && SEARCHOPS_LIVE=1 pytest   # against the evaluation stack
cd console && npm ci && npm test
```
