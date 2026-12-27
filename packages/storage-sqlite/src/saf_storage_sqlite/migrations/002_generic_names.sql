-- S-02: generic names
ALTER TABLE ticket_shadow RENAME COLUMN department_ref TO group_ref;

DROP TRIGGER knowledge_fts_ai;
DROP TRIGGER knowledge_fts_ad;
DROP TRIGGER knowledge_fts_au;
CREATE TABLE knowledge_chunks_new (
    id                INTEGER PRIMARY KEY,
    tenant_id         TEXT NOT NULL,
    chunk_id          TEXT NOT NULL,
    source_type       TEXT NOT NULL CHECK (source_type IN ('article', 'template', 'approved_solution')),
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
INSERT INTO knowledge_chunks_new
SELECT id, tenant_id, chunk_id,
       CASE source_type WHEN 'faq' THEN 'article' WHEN 'canned' THEN 'template' ELSE source_type END,
       visibility, acl_scope, status, effective_from, effective_to, product_version, language,
       approved_by, source_updated_at, source_hash, title, body, subject_ref
FROM knowledge_chunks;
DROP TABLE knowledge_chunks;
ALTER TABLE knowledge_chunks_new RENAME TO knowledge_chunks;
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
INSERT INTO knowledge_fts (knowledge_fts) VALUES ('rebuild');
