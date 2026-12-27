"""Customer attachments (H-13): stored under hashed names, checked by
content, read as text only, as the customer wrote it. Never executed, never unpacked.
"""

from .kinds import AttachmentRefused, Kind, refuse_name
from .limits import DEFAULT_LIMITS, Limits
from .problems import KnownProblem, load_known_problems
from .reading import ERROR_WORDS, Coverage, Finding, Query, Report, Tools, read_report
from .store import AttachmentStore, FileRef, Stored

__all__ = [
    "DEFAULT_LIMITS",
    "ERROR_WORDS",
    "AttachmentRefused",
    "AttachmentStore",
    "Coverage",
    "FileRef",
    "Finding",
    "Kind",
    "KnownProblem",
    "Limits",
    "Query",
    "Report",
    "Stored",
    "Tools",
    "load_known_problems",
    "read_report",
    "refuse_name",
]
