# saf-storage-sqlite

Embedded storage (T-04): SQLite WAL with `busy_timeout=5000` and `foreign_keys=ON`, `synchronous=FULL` for the
ledger profile, FTS5 self-check, network file-system guard, single-writer `WriterQueue`, the 11 tables of the v2.1
baseline plus `knowledge_fts` and `model_spend` (money for paid model calls,
[ADR-014](../../docs/adr/ADR-014-daily-money-limit.md)), an append-only hash-chained `audit_trail_decisions`, and `delete_subject_data` for
GDPR erasure.
