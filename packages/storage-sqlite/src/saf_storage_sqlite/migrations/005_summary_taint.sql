-- H-02: the trust label of a case summary was inside the text, as {"v": 1, "taint": ..., "text": ...}.
-- A row without a readable label counts as text of a customer, as before.
ALTER TABLE case_summaries ADD COLUMN taint TEXT NOT NULL DEFAULT 'UNTRUSTED_EXTERNAL'
    CHECK (taint IN
        ('TRUSTED_SYSTEM', 'TRUSTED_CURATED_KB', 'UNTRUSTED_ARCHIVE', 'UNTRUSTED_EXTERNAL'));
UPDATE case_summaries
SET taint = json_extract(summary, '$.taint'), summary = json_extract(summary, '$.text')
WHERE CASE WHEN json_valid(summary) THEN
    json_type(summary) = 'object' AND json_type(summary, '$.text') = 'text'
    AND json_extract(summary, '$.taint') IN
        ('TRUSTED_SYSTEM', 'TRUSTED_CURATED_KB', 'UNTRUSTED_ARCHIVE', 'UNTRUSTED_EXTERNAL')
    ELSE 0 END;
