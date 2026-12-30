CREATE SCHEMA IF NOT EXISTS pl;

CREATE TABLE IF NOT EXISTS pl.writer_lock (marker INTEGER);
CREATE TABLE IF NOT EXISTS pl.usage_fact (
    tenant_id VARCHAR(128) NOT NULL,
    event_id VARCHAR(64) NOT NULL,
    processing_version VARCHAR(128) NOT NULL,
    request_id VARCHAR(256) NOT NULL,
    event_time TIMESTAMPTZ NOT NULL,
    service VARCHAR(128) NOT NULL,
    outcome VARCHAR(7) NOT NULL,
    pages_processed INTEGER NOT NULL,
    contract_version VARCHAR(128) NOT NULL,
    source_hash VARCHAR(64) NOT NULL,
    result_hash VARCHAR(64) NOT NULL,
    rate_id VARCHAR(128) NOT NULL,
    currency VARCHAR(8) NOT NULL,
    budget_policy_version VARCHAR(128) NOT NULL,
    rate_per_page DECIMAL(18,6) NOT NULL,
    budget_amount DECIMAL(18,6) NOT NULL,
    estimated_charge DECIMAL(18,6) NOT NULL,
    billing_period DATE NOT NULL
) DISTSTYLE AUTO SORTKEY (billing_period, tenant_id);

CREATE TABLE IF NOT EXISTS pl.batch_commits (
    generation VARCHAR(128) NOT NULL,
    batch_id BIGINT NOT NULL,
    manifest_uri VARCHAR(2048) NOT NULL,
    manifest_hash VARCHAR(64) NOT NULL,
    input_count INTEGER NOT NULL,
    valid_count INTEGER NOT NULL,
    rejected_count INTEGER NOT NULL,
    inserted_count INTEGER NOT NULL,
    publish_alerts BOOLEAN NOT NULL DEFAULT FALSE,
    committed_at TIMESTAMPTZ NOT NULL DEFAULT GETDATE()
);
