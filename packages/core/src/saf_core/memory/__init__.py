"""3-layer memory with trust labels, TTL and GDPR erasure (T-15, ADR-009, ADR-010)."""

from .blobs import BlobDeletion, BlobStore, InvalidBlobRefError, check_blob_ref
from .dag import DagMessage, NewMessage
from .errors import (
    BlobDirectoryRequiredError,
    CorruptedDAGError,
    DuplicateMessageError,
    FactKeyNotAllowedError,
    FactValueRejectedError,
    MemoryLayerError,
    MessageNotFoundError,
    SubjectChangeError,
)
from .facts import (
    DEFAULT_FACT_ALLOWLIST,
    CustomerFact,
    EffectiveFact,
    FactWrite,
    resolve_effective_fact,
)
from .manager import (
    DEFAULT_MESSAGE_TTL,
    DEFAULT_SUMMARY_TTL,
    ErasureTargets,
    MemoryConfig,
    MemoryManager,
    SubjectCache,
)
from .retention import PurgeReport, SubjectDeletionReport
from .summaries import CaseSummary, NewSummary
from .trust import (
    StoredInjectionBlockedError,
    TaintedText,
    TaintedValue,
    TrustLevel,
    combine,
    detect_stored_injection,
    guard_memory_write,
    is_trusted,
    merge_taint,
    propagate_taint,
)

__all__ = [
    "DEFAULT_FACT_ALLOWLIST",
    "DEFAULT_MESSAGE_TTL",
    "DEFAULT_SUMMARY_TTL",
    "BlobDeletion",
    "BlobDirectoryRequiredError",
    "BlobStore",
    "CaseSummary",
    "CorruptedDAGError",
    "CustomerFact",
    "DagMessage",
    "DuplicateMessageError",
    "EffectiveFact",
    "ErasureTargets",
    "FactKeyNotAllowedError",
    "FactValueRejectedError",
    "FactWrite",
    "InvalidBlobRefError",
    "MemoryConfig",
    "MemoryLayerError",
    "MemoryManager",
    "MessageNotFoundError",
    "NewMessage",
    "NewSummary",
    "PurgeReport",
    "StoredInjectionBlockedError",
    "SubjectCache",
    "SubjectChangeError",
    "SubjectDeletionReport",
    "TaintedText",
    "TaintedValue",
    "TrustLevel",
    "check_blob_ref",
    "combine",
    "detect_stored_injection",
    "guard_memory_write",
    "is_trusted",
    "merge_taint",
    "propagate_taint",
    "resolve_effective_fact",
]
