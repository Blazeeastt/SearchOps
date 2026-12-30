-- The catalogue database is the source of truth. Everything downstream can be rebuilt from it.

CREATE TABLE IF NOT EXISTS products (
    sku        text PRIMARY KEY,
    version    bigint      NOT NULL CHECK (version > 0),
    deleted    boolean     NOT NULL DEFAULT false,
    doc        jsonb       NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- Every overwritten state is kept, which is what makes a bad supplier feed reversible.
CREATE TABLE IF NOT EXISTS products_history (
    id          bigserial PRIMARY KEY,
    sku         text        NOT NULL,
    version     bigint      NOT NULL,
    deleted     boolean     NOT NULL,
    doc         jsonb       NOT NULL,
    updated_at  timestamptz NOT NULL,
    replaced_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS products_history_sku ON products_history (sku, id DESC);

CREATE OR REPLACE FUNCTION keep_product_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO products_history (sku, version, deleted, doc, updated_at)
    VALUES (OLD.sku, OLD.version, OLD.deleted, OLD.doc, OLD.updated_at);
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS products_keep_history ON products;
CREATE TRIGGER products_keep_history BEFORE UPDATE ON products
    FOR EACH ROW WHEN (OLD.doc IS DISTINCT FROM NEW.doc OR OLD.deleted IS DISTINCT FROM NEW.deleted)
    EXECUTE FUNCTION keep_product_history();

-- Transactional outbox: a change and its event commit together or not at all.
CREATE TABLE IF NOT EXISTS outbox (
    id         bigserial PRIMARY KEY,
    sku        text        NOT NULL,
    version    bigint      NOT NULL,
    op         text        NOT NULL CHECK (op IN ('upsert', 'delete')),
    doc        jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);
-- Rows an operator moved aside because they can never be published.
CREATE TABLE IF NOT EXISTS outbox_parked (LIKE outbox, parked_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS runtime_config (
    key        text PRIMARY KEY,
    value      jsonb       NOT NULL,
    version    int         NOT NULL DEFAULT 1,
    changed_by text        NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS config_history (
    id         bigserial PRIMARY KEY,
    key        text        NOT NULL,
    version    int         NOT NULL,
    value      jsonb       NOT NULL,
    changed_by text        NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE OR REPLACE FUNCTION keep_config_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO config_history (key, version, value, changed_by, changed_at)
    VALUES (NEW.key, NEW.version, NEW.value, NEW.changed_by, NEW.changed_at);
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS config_keep_history ON runtime_config;
CREATE TRIGGER config_keep_history AFTER INSERT OR UPDATE ON runtime_config
    FOR EACH ROW EXECUTE FUNCTION keep_config_history();

INSERT INTO runtime_config (key, value, changed_by) VALUES
    ('relay',   '{"enabled": true, "batch_size": 500, "publish_deletes": true}', 'setup'),
    ('indexer', '{"paused": false, "apply_deletes": true, "embedding_version": "v1"}', 'setup'),
    ('search',  '{"title_boost": 3.0, "brand_boost": 2.0, "category_boost": 1.5, "description_boost": 1.0,
                  "lexical_weight": 0.5, "vector_weight": 0.5, "embedding_version": "v1", "filters": []}', 'setup')
ON CONFLICT (key) DO NOTHING;

-- Per-supplier statistics from the last time the catalogue was known to be healthy.
CREATE TABLE IF NOT EXISTS supplier_baseline (
    supplier text PRIMARY KEY,
    stats    jsonb NOT NULL,
    taken_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS relevance_baseline (
    name     text PRIMARY KEY,
    scores   jsonb NOT NULL,
    taken_at timestamptz NOT NULL DEFAULT now()
);

-- Incidents, diagnoses and fixes.
CREATE TABLE IF NOT EXISTS incidents (
    id         bigserial PRIMARY KEY,
    symptom    text        NOT NULL,
    status     text        NOT NULL DEFAULT 'open',
    root_cause text,
    diagnosis  jsonb,
    trace      jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    closed_at  timestamptz
);
CREATE TABLE IF NOT EXISTS proposals (
    id          bigserial PRIMARY KEY,
    incident_id bigint REFERENCES incidents (id),
    action      text        NOT NULL,
    params      jsonb       NOT NULL,
    rationale   text        NOT NULL,
    proposed_by text        NOT NULL,
    status      text        NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected', 'applying', 'applied', 'failed', 'rolled_back')),
    preview     jsonb,
    decided_by  text,
    decided_at  timestamptz,
    undo        jsonb,
    result      jsonb,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- Append-only and hash-chained: each row's hash covers the row before it.
CREATE TABLE IF NOT EXISTS audit_log (
    id        bigserial PRIMARY KEY,
    at        timestamptz NOT NULL DEFAULT now(),
    actor     text        NOT NULL,
    event     text        NOT NULL,
    detail    jsonb       NOT NULL,
    prev_hash text        NOT NULL,
    hash      text        NOT NULL
);
CREATE OR REPLACE FUNCTION refuse_audit_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END $$;
DROP TRIGGER IF EXISTS audit_is_append_only ON audit_log;
CREATE TRIGGER audit_is_append_only BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION refuse_audit_change();

-- Database roles back up the tool permissions: even a tool with a bug cannot write what its role may not.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'searchops_reader') THEN
        CREATE ROLE searchops_reader LOGIN PASSWORD 'reader';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'searchops_proposer') THEN
        CREATE ROLE searchops_proposer LOGIN PASSWORD 'proposer';
    END IF;
END $$;
GRANT USAGE ON SCHEMA public TO searchops_reader, searchops_proposer;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO searchops_reader, searchops_proposer;
GRANT INSERT ON proposals TO searchops_proposer;
GRANT USAGE ON SEQUENCE proposals_id_seq TO searchops_proposer;
