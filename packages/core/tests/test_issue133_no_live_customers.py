"""Issue #133: the code refuses customer replies to real recipients, whatever the configuration
says. Only a change of ``LIVE_CUSTOMERS_APPROVED``, after a new decision of the owner, lifts it."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import ALICE, ReplyBench, reply_ticket, run
from pydantic import ValidationError
from saf_adapter_sdk import AdapterConfigError
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core import SafConfig
from saf_core.replies import ReplyRefused
from saf_core.replies import config as replies_config
from saf_core.replies.config import RepliesConfig, load_replies_config
from saf_core.replies.sender import ReplySender


def load(**section: Any) -> RepliesConfig:
    return load_replies_config(SafConfig.model_validate({"customer_replies": section}))


@pytest.mark.parametrize("value", [False, "false", "off", 0])
@pytest.mark.parametrize("enabled", [True, False])
def test_the_core_does_not_start_with_real_recipients(value: object, enabled: bool) -> None:
    with pytest.raises(AdapterConfigError) as caught:
        load(enabled=enabled, test_targets_only=value)
    text = str(caught.value)
    assert "customer_replies.test_targets_only" in text and "owner has not approved" in text
    with pytest.raises(ValidationError):
        RepliesConfig.model_validate({"test_targets_only": value})


def test_test_recipients_stay_possible() -> None:
    assert load(enabled=True).test_targets_only and load(test_targets_only=True).test_targets_only
    with pytest.raises(AdapterConfigError, match="invalid customer_replies: draft_ttl_sec"):
        load(draft_ttl_sec=1)


def _unchecked(bench: ReplyBench) -> ReplySender:
    """A configuration that went past the check at the start."""
    config = bench.replies.model_copy(update={"test_targets_only": False})
    return ReplySender(bench.gate, bench.records, bench.ledger, config)


def test_the_sender_refuses_a_real_recipient_too(tmp_path: Path) -> None:
    adapter = FakeReplyAdapter(tickets=[reply_ticket()])  # contact_a is no test recipient
    bench = ReplyBench(tmp_path / "a", adapter=adapter)
    sender = _unchecked(bench)
    review = run(sender.review(bench.prepare().reply_id))
    with pytest.raises(ReplyRefused, match="not_a_test_target"):
        sender.approve(review, ALICE)
    assert bench.sent == []


def test_a_recipient_that_became_real_after_the_approval_is_refused(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path / "a")
    sender = _unchecked(bench)
    approval = bench.approve(bench.prepare())
    bench.adapter.test_recipients = set()
    with pytest.raises(ReplyRefused, match="not_a_test_target"):
        run(sender.send(approval, ALICE))
    assert bench.sent == []


def test_the_connector_is_told_test_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bench = ReplyBench(tmp_path / "a")
    seen: list[bool] = []
    send = bench.adapter.send_customer_reply

    async def spy(request: Any, *_: Any) -> Any:
        seen.append(request.test_only)
        return await send(request)

    monkeypatch.setattr(bench.adapter, "send_customer_reply", spy)
    run(_unchecked(bench).send(bench.approve(bench.prepare()), ALICE))
    assert seen == [True]


def test_the_block_is_a_fixed_value_in_the_code() -> None:
    """Not read from a document, a setting or the environment."""
    tree = ast.parse(Path(replies_config.__file__).read_text(encoding="utf-8"))
    found = [
        node.value
        for node in tree.body
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == "LIVE_CUSTOMERS_APPROVED"
    ]
    assert [ast.unparse(value) for value in found if value is not None] == ["False"]
