"""The settings of a connector that influence answers are part of the recorded identity."""

from __future__ import annotations

from typing import Any

import pytest
from core_testkit import run_sync
from pydantic import ValidationError
from saf_adapter_sdk import AdapterCapabilities, settings_hash
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_core.identity import NOT_RECORDED, ConnectorIdentity


def _recorded(settings: dict[str, Any] | None) -> object:
    caps: AdapterCapabilities = run_sync(FakeAdapter().get_capabilities())
    found = None if settings is None else settings_hash(settings)
    identity = ConnectorIdentity(FakeAdapter())
    identity.noted(caps.model_copy(update={"settings_sha256": found}))
    return identity.as_dict()["connector_settings"]


def test_another_list_of_fields_is_another_identity() -> None:
    assert _recorded({"fields": ["os"]}) != _recorded({"fields": ["os", "version"]})
    assert _recorded({"fields": []}) != _recorded({"fields": [], "conversations": True})


def test_the_order_in_the_file_does_not_matter() -> None:
    one = {"fields": ["os", "version"], "labels": {"a": 1, "b": 2}}
    other = {"labels": {"b": 2, "a": 1}, "fields": {"version", "os"}}
    assert _recorded(one) == _recorded(other)


def test_a_connector_that_does_not_tell_is_said() -> None:
    assert _recorded(None) == NOT_RECORDED


def test_only_a_hash_is_taken() -> None:
    caps: AdapterCapabilities = run_sync(FakeAdapter().get_capabilities())
    with pytest.raises(ValidationError):
        AdapterCapabilities.model_validate(caps.model_dump() | {"settings_sha256": "FAKE_key"})
