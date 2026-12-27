"""Write reliability (T-12): Execution Ledger, Read-after-Timeout reconciler, audit hash chain.

ADR-005 (timeout ≠ error, PARTIAL_FAILURE instead of a saga) and ADR-010 (hash chain, Zero-PII).
Adapter-agnostic: behaviour switches only on ``AdapterCapabilities``.
"""

from saf_storage_sqlite import IdempotencyPayloadMismatchError  # one error for both layers

from .audit_trail import (
    AUDIT_FIELDS,
    AuditTrailWriter,
    AuditZeroPIIViolationError,
    ChainAnchor,
    ChainVerdict,
    check_zero_pii,
)
from .ledger import (
    REFUSED_BEFORE_SEND,
    SENT_UNKNOWN_OUTCOME,
    ExecutionLedger,
    ExecutionResult,
    InProgressError,
    KeyParts,
    LedgerEntry,
    LedgerError,
    LedgerStatus,
    LedgerStep,
    MultiStepResult,
    StepChange,
    StepKey,
    WriteNotConfirmedError,
    idempotency_key,
    payload_hash,
)
from .reconciler import (
    AMBIGUOUS_WRITE_OUTCOME,
    DEFAULT_BACKOFF_SEC,
    PARTIAL_FAILURE_REASON,
    HumanQueue,
    HumanReviewRequest,
    ReconcileSettings,
    WriteReconciler,
)

__all__ = [
    "AMBIGUOUS_WRITE_OUTCOME",
    "AUDIT_FIELDS",
    "DEFAULT_BACKOFF_SEC",
    "PARTIAL_FAILURE_REASON",
    "REFUSED_BEFORE_SEND",
    "SENT_UNKNOWN_OUTCOME",
    "AuditTrailWriter",
    "ChainAnchor",
    "AuditZeroPIIViolationError",
    "ChainVerdict",
    "ExecutionLedger",
    "ExecutionResult",
    "HumanQueue",
    "HumanReviewRequest",
    "IdempotencyPayloadMismatchError",
    "InProgressError",
    "KeyParts",
    "LedgerEntry",
    "LedgerError",
    "LedgerStatus",
    "LedgerStep",
    "MultiStepResult",
    "ReconcileSettings",
    "StepChange",
    "StepKey",
    "WriteNotConfirmedError",
    "WriteReconciler",
    "check_zero_pii",
    "idempotency_key",
    "payload_hash",
]
