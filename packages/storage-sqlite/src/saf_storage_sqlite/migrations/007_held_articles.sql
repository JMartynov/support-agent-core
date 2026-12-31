-- Articles from the helpdesk whose text looks like an instruction to an AI. Such an article is not
-- found until a person has looked at it. A decision counts for this text only (source_hash).
CREATE TABLE held_articles (
    tenant_id   TEXT NOT NULL,
    chunk_id    TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    visibility  TEXT NOT NULL,
    acl_scope   TEXT,
    state       TEXT NOT NULL CHECK (state IN ('held', 'cleared')),
    since       TEXT NOT NULL,
    decided_by  TEXT,
    PRIMARY KEY (tenant_id, chunk_id)
);
