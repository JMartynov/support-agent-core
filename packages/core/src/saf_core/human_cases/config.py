"""The ``human_cases`` section of ``saf.yaml``. Without it no case is stored and nobody is told."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError
from saf_adapter_sdk import AdapterConfigError

from ..config import SafConfig


class HumanCasesConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: StrictBool = False
    #: ``ticket_note``: one internal note in the ticket for each case. Another way gets its own
    #: name here and its own entry in ``tell.WAYS``.
    tell_by: Literal["nothing", "ticket_note"] = "nothing"
    #: Ids, reasons and times; no text of a ticket and no name.
    database: Path = Path("saf_cases.sqlite")
    #: How many are told in one run. After a failure of the helpdesk many tickets can wait.
    most_told_per_run: int = Field(default=10, ge=1, le=100)
    #: How long a settled case is kept.
    retention_days: int = Field(default=90, ge=1, le=365)


def load_human_cases_config(config: SafConfig) -> HumanCasesConfig:
    raw = (config.model_extra or {}).get("human_cases")
    raw = {} if raw is None else raw
    if not isinstance(raw, Mapping):
        raise AdapterConfigError("human_cases must be a mapping")
    try:
        section = HumanCasesConfig.model_validate(dict(raw))
    except ValidationError as exc:
        names = sorted({".".join(map(str, e["loc"])) for e in exc.errors()})
        raise AdapterConfigError(f"invalid human_cases: {', '.join(names)}") from None
    return section.model_copy(update={"database": config.base_dir / section.database})
