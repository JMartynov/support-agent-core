"""Version of the adapter API that plugins implement (ADR-012)."""

from __future__ import annotations

from typing import Final

#: Semantic version of the adapter interface. Plugins declare the major version they implement
#: (``SAF_SDK_API_MAJOR`` in the module of their factory); the registry refuses a mismatch.
SDK_API_VERSION: Final = "2.4.0"
SDK_API_MAJOR: Final = int(SDK_API_VERSION.split(".", 1)[0])
