-- T-04 FR-04-06: the 11 tables of the v2.1 baseline (section 9.4), the knowledge FTS5 index,
-- and the append-only guard on audit_trail_decisions. Timestamps are ISO-8601 UTC text.

CREATE TABLE ticket_shadow (
    tenant_id                TEXT NOT NULL,
    ticket_id                TEXT NOT NULL,
    etag                     TEXT,
    external_updated_at      TEXT,
    assigned_staff_ref       TEXT,
    department_ref           TEXT,
    is_vip                   INTEGER NOT NULL DEFAULT 0 CHECK (is_vip IN (0, 1)),
    is_legal_or_billing_hold INTEGER NOT NULL DEFAULT 0 CHECK (is_legal_or_billing_hold IN (0, 1)),
    cluster_id               TEXT,
    bucket                   TEXT,
    acl_scope                TEXT,
    last_msg_hash            TEXT,
    PRIMARY KEY (tenant_id, ticket_id)
);

CREATE TABLE audit_events (
    id              INTEGER PRIMARY KEY,
    tenant_id       TEXT NOT NULL,
    ticket_id       TEXT NOT NULL,
    event_type      TEXT NOT NULL,
    occurred_at     TEXT NOT NULL,
    actor_ref       TEXT,
    is_agent_action INTEGER NOT NULL DEFAULT 0 CHECK (is_agent_action IN (0, 1)),
    correlation_id  TEXT,
    payload_json    TEXT
);
CREATE INDEX audit_events_ticket ON audit_events (tenant_id, ticket_id, occurred_at);

CREATE TABLE execution_ledger (
    tenant_id             TEXT NOT NULL,
    idempotency_key       TEXT NOT NULL,
    step_index            INTEGER NOT NULL,
    payload_hash          TEXT NOT NULL,
    correlation_id        TEXT NOT NULL,
    status                TEXT NOT NULL CHECK (status IN
        ('PENDING', 'SUCCEEDED', 'FAILED', 'RECONCILING', 'AMBIGUOUS', 'PARTIAL_FAILURE')),
    attempts              INTEGER NOT NULL DEFAULT 0,
    lease_owner           TEXT,
    lease_expires_at      TEXT,
    reconcile_deadline_at TEXT,
    external_result_ref   TEXT,
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL,
    PRIMARY KEY (tenant_id, idempotency_key, step_index)
);

CREATE TABLE knowledge_chunks (
    id                INTEGER PRIMARY KEY,
    tenant_id         TEXT NOT NULL,
    chunk_id          TEXT NOT NULL,
    source_type       TEXT NOT NULL CHECK (source_type IN ('faq', 'canned', 'approved_solution')),
    visibility        TEXT NOT NULL CHECK (visibility IN ('public', 'internal')),
    acl_scope         TEXT,
    status            TEXT NOT NULL CHECK (status IN ('active', 'deprecated', 'draft')),
    effective_from    TEXT,
    effective_to      TEXT,
    product_version   TEXT,
    language          TEXT NOT NULL,
    approved_by       TEXT,
    source_updated_at TEXT NOT NULL,
    source_hash       TEXT NOT NULL,
    title             TEXT NOT NULL,
    body              TEXT NOT NULL,
    subject_ref       TEXT,
    UNIQUE (tenant_id, chunk_id)
);

CREATE VIRTUAL TABLE knowledge_fts USING fts5(
    title, body, content='knowledge_chunks', content_rowid='id'
);
CREATE TRIGGER knowledge_fts_ai AFTER INSERT ON knowledge_chunks BEGIN
    INSERT INTO knowledge_fts (rowid, title, body) VALUES (new.id, new.title, new.body);
END;
CREATE TRIGGER knowledge_fts_ad AFTER DELETE ON knowledge_chunks BEGIN
    INSERT INTO knowledge_fts (knowledge_fts, rowid, title, body)
    VALUES ('delete', old.id, old.title, old.body);
END;
CREATE TRIGGER knowledge_fts_au AFTER UPDATE ON knowledge_chunks BEGIN
    INSERT INTO knowledge_fts (knowledge_fts, rowid, title, body)
    VALUES ('delete', old.id, old.title, old.body);
    INSERT INTO knowledge_fts (rowid, title, body) VALUES (new.id, new.title, new.body);
END;

CREATE TABLE workflow_runs (
    run_id             TEXT PRIMARY KEY,
    tenant_id          TEXT NOT NULL,
    trigger_event_id   TEXT,
    parent_run_id      TEXT REFERENCES workflow_runs (run_id),
    ticket_id          TEXT,
    fsm_state          TEXT NOT NULL,
    autonomy_phase     TEXT,
    estimated_cost_usd REAL,
    currency           TEXT,
    pricing_version    TEXT,
    error_code         TEXT,
    retry_count        INTEGER NOT NULL DEFAULT 0,
    degraded_mode      INTEGER NOT NULL DEFAULT 0 CHECK (degraded_mode IN (0, 1)),
    started_at         TEXT NOT NULL,
    finished_at        TEXT
);

CREATE TABLE audit_trail_decisions (
    seq           INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id     TEXT NOT NULL,
    run_id        TEXT,
    decision_type TEXT NOT NULL,
    decision_json TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    prev_hash     TEXT NOT NULL,
    entry_hash    TEXT NOT NULL UNIQUE,
    UNIQUE (tenant_id, prev_hash)  -- one successor per entry: concurrent appends cannot fork
);
CREATE TRIGGER audit_trail_decisions_no_update BEFORE UPDATE ON audit_trail_decisions BEGIN
    SELECT RAISE(ABORT, 'audit_trail_decisions is immutable');
END;
CREATE TRIGGER audit_trail_decisions_no_delete BEFORE DELETE ON audit_trail_decisions BEGIN
    SELECT RAISE(ABORT, 'audit_trail_decisions is immutable');
END;

CREATE TABLE feedback_events (
    id                INTEGER PRIMARY KEY,
    tenant_id         TEXT NOT NULL,
    run_id            TEXT REFERENCES workflow_runs (run_id),
    action            TEXT NOT NULL,
    corrected_json    TEXT,
    reviewer_role     TEXT,
    audit_sample_flag INTEGER NOT NULL DEFAULT 0 CHECK (audit_sample_flag IN (0, 1)),
    created_at        TEXT NOT NULL
);

CREATE TABLE sync_cursors (
    tenant_id  TEXT NOT NULL,
    source     TEXT NOT NULL,
    cursor     TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, source)
);

CREATE TABLE message_dag (
    tenant_id         TEXT NOT NULL,
    message_id        TEXT NOT NULL,
    parent_message_id TEXT,
    subject_ref       TEXT NOT NULL,
    ticket_id         TEXT,
    content_hash      TEXT,
    blob_ref          TEXT,
    created_at        TEXT NOT NULL,
    expires_at        TEXT,
    PRIMARY KEY (tenant_id, message_id)
);
CREATE INDEX message_dag_subject ON message_dag (tenant_id, subject_ref);

CREATE TABLE case_summaries (
    tenant_id   TEXT NOT NULL,
    summary_id  TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    ticket_id   TEXT,
    summary     TEXT NOT NULL,
    blob_ref    TEXT,
    created_at  TEXT NOT NULL,
    expires_at  TEXT,
    PRIMARY KEY (tenant_id, summary_id)
);
CREATE INDEX case_summaries_subject ON case_summaries (tenant_id, subject_ref);

CREATE TABLE customer_facts (
    tenant_id       TEXT NOT NULL,
    subject_ref     TEXT NOT NULL,
    fact_key        TEXT NOT NULL,
    fact_value      TEXT NOT NULL,
    source_of_truth TEXT NOT NULL,
    verified_at     TEXT,
    updated_at      TEXT NOT NULL,
    PRIMARY KEY (tenant_id, subject_ref, fact_key)
);
