"""Known problems of a product, from the tenant's configuration (H-13).

Plain texts, no patterns: a problem is found when each of its texts is in the file, in any line.

    problems:
      - id: tls_too_old
        meaning: The server requires a newer TLS version.
        all_of: ["SSLHandshakeException", "protocol_version"]
        status: proposed  # or confirmed
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from saf_adapter_sdk import AdapterConfigError

MAX_FILE_BYTES = 256 * 1024


class KnownProblem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: ``confirmed``: the product team has checked text and meaning. Anything else is shown as a
    #: possible cause only.
    status: Literal["proposed", "confirmed"] = "proposed"
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    meaning: str = Field(min_length=1, max_length=300)
    all_of: tuple[Annotated[str, Field(min_length=4, max_length=200)], ...] = Field(
        min_length=1, max_length=5
    )


class _File(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    problems: tuple[KnownProblem, ...] = Field(max_length=100)


def load_known_problems(path: Path) -> tuple[KnownProblem, ...]:
    try:
        with path.open("rb") as file:
            raw = file.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise AdapterConfigError("known_problems_file is too large")
        found = _File.model_validate(yaml.safe_load(raw)).problems
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise AdapterConfigError(f"known_problems_file: {type(exc).__name__}") from None
    if len({p.id for p in found}) != len(found):
        raise AdapterConfigError("known_problems_file: an id is used twice")
    return found
