"""Issue #133 for ticket changes: the code refuses changes in a real helpdesk, whatever the
configuration says. Only a change of ``LIVE_CHANGES_APPROVED``, after a decision of the owner,
lifts it."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import ALICE, run
from pydantic import ValidationError
from saf_adapter_sdk import AdapterConfigError
from saf_core import SafConfig
from saf_core.changes import ChangesConfig
from saf_core.changes import config as changes_config
from saf_core.changes.applier import ChangeApplier
from saf_core.changes.config import load_changes_config
from saf_core.replies.models import ReplyRefused
from test_issue102_ticket_changes import Bench


def load(**section: Any) -> ChangesConfig:
    return load_changes_config(SafConfig.model_validate({"ticket_changes": section}))


@pytest.mark.parametrize("enabled", [True, False])
def test_the_core_does_not_start_with_changes_in_a_real_helpdesk(enabled: bool) -> None:
    with pytest.raises(AdapterConfigError) as caught:
        load(enabled=enabled, test_targets_only=False)
    text = str(caught.value)
    assert "ticket_changes.test_targets_only" in text and "owner has not approved" in text
    with pytest.raises(ValidationError):
        ChangesConfig(test_targets_only=False)


def test_test_systems_stay_possible() -> None:
    assert load(enabled=True).test_targets_only and load(test_targets_only=True).test_targets_only
    with pytest.raises(AdapterConfigError, match="invalid ticket_changes: draft_ttl_sec"):
        load(draft_ttl_sec=1)


@pytest.fixture
def unchecked(tmp_path: Path) -> Bench:
    """A configuration that went past the check at the start."""
    bench = Bench(tmp_path)
    old = bench.applier
    config = bench.config.model_copy(update={"test_targets_only": False})
    bench.applier = ChangeApplier(
        bench.adapter, old.auth, old.kill_switch, bench.records, bench.ledger, config
    )
    return bench


def test_a_change_in_a_real_helpdesk_is_not_approved(unchecked: Bench) -> None:
    unchecked.adapter.changes_are_test = False  # type: ignore[misc]
    review = run(unchecked.applier.review(unchecked.propose()))
    with pytest.raises(ReplyRefused, match="not_a_test_target"):
        unchecked.applier.approve(review, ALICE)


def test_a_helpdesk_that_became_real_after_the_approval_is_refused(unchecked: Bench) -> None:
    approval = unchecked.approved()
    unchecked.adapter.changes_are_test = False  # type: ignore[misc]
    with pytest.raises(ReplyRefused, match="not_a_test_target"):
        unchecked.apply(approval)
    assert unchecked.adapter.post_calls == 0 and unchecked.value() == "open"


def test_the_connector_is_told_test_only(unchecked: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bool] = []
    change = unchecked.adapter.apply_metadata_change

    async def spy(request: Any, *rest: Any) -> Any:
        seen.append(request.test_only)
        return await change(request, *rest)

    monkeypatch.setattr(unchecked.adapter, "apply_metadata_change", spy)
    unchecked.apply(unchecked.approved())
    assert seen == [True]


def test_the_block_is_a_fixed_value_in_the_code() -> None:
    """Not read from a document, a setting or the environment."""
    tree = ast.parse(Path(changes_config.__file__).read_text(encoding="utf-8"))
    values = [
        node.value
        for node in tree.body
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == "LIVE_CHANGES_APPROVED"
    ]
    assert [ast.unparse(value) for value in values if value is not None] == ["False"]
