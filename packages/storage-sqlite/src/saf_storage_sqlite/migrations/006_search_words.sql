-- Word stems ("changes" also finds "changed") and search words per article. The search words are
-- set by a person, never by the helpdesk sync, and are no part of the article.
ALTER TABLE knowledge_chunks ADD COLUMN search_words TEXT NOT NULL DEFAULT '';
DROP TRIGGER knowledge_fts_ai;
DROP TRIGGER knowledge_fts_ad;
DROP TRIGGER knowledge_fts_au;
DROP TABLE knowledge_fts;
CREATE VIRTUAL TABLE knowledge_fts USING fts5(
    title, body, search_words,
    content='knowledge_chunks', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER knowledge_fts_ai AFTER INSERT ON knowledge_chunks BEGIN
    INSERT INTO knowledge_fts (rowid, title, body, search_words)
    VALUES (new.id, new.title, new.body, new.search_words);
END;
CREATE TRIGGER knowledge_fts_ad AFTER DELETE ON knowledge_chunks BEGIN
    INSERT INTO knowledge_fts (knowledge_fts, rowid, title, body, search_words)
    VALUES ('delete', old.id, old.title, old.body, old.search_words);
END;
CREATE TRIGGER knowledge_fts_au AFTER UPDATE ON knowledge_chunks BEGIN
    INSERT INTO knowledge_fts (knowledge_fts, rowid, title, body, search_words)
    VALUES ('delete', old.id, old.title, old.body, old.search_words);
    INSERT INTO knowledge_fts (rowid, title, body, search_words)
    VALUES (new.id, new.title, new.body, new.search_words);
END;
INSERT INTO knowledge_fts (knowledge_fts) VALUES ('rebuild');
