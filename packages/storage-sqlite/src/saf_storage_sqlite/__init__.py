"""SQLite storage: WAL engine, migrations, execution ledger, audit trail, FTS5 (T-04)."""

from .engine import TABLES, Database, detect_fs_type, init_db
from .errors import (
    FTS5UnavailableError,
    IdempotencyPayloadMismatchError,
    NewerDatabaseError,
    PersonalDataInAuditError,
    StorageError,
    UnsafeFilesystemError,
)
from .gdpr import delete_subject_data
from .repositories import (
    LeaseClaim,
    append_decision,
    chain_head,
    claim_lease,
    first_chain_break,
    get_ledger_step,
    get_workflow_run,
    insert_ledger_step,
    insert_workflow_run,
    list_reconcilable,
    search_knowledge,
    update_ledger_status,
    upsert_knowledge_chunk,
    verify_hash_chain,
)
from .spend import (
    DaySpend,
    SpendCall,
    SpendCurrencyError,
    SpendLimit,
    day_spend,
    reserve_spend,
    settle_spend,
)
from .writer_queue import WriterQueue

__version__ = "0.1.0"

__all__ = [
    "TABLES",
    "Database",
    "DaySpend",
    "FTS5UnavailableError",
    "IdempotencyPayloadMismatchError",
    "LeaseClaim",
    "PersonalDataInAuditError",
    "SpendCall",
    "SpendCurrencyError",
    "SpendLimit",
    "StorageError",
    "UnsafeFilesystemError",
    "NewerDatabaseError",
    "WriterQueue",
    "append_decision",
    "chain_head",
    "claim_lease",
    "day_spend",
    "delete_subject_data",
    "detect_fs_type",
    "first_chain_break",
    "get_ledger_step",
    "get_workflow_run",
    "init_db",
    "insert_ledger_step",
    "insert_workflow_run",
    "list_reconcilable",
    "reserve_spend",
    "search_knowledge",
    "settle_spend",
    "update_ledger_status",
    "upsert_knowledge_chunk",
    "verify_hash_chain",
]
