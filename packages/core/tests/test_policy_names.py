"""A misspelled name in a policy file stops the start."""

from __future__ import annotations

from pathlib import Path

import pytest
from saf_adapter_sdk import AdapterConfigError
from saf_core.config import CoreSettings, load_config, load_core_settings


def start(root: Path, *files: str) -> CoreSettings:
    names = [f"policy_{number}.yaml" for number in range(len(files))]
    for name, text in zip(names, files, strict=True):
        (root / name).write_text(text, encoding="utf-8")
    config = root / "saf.yaml"
    config.write_text(f"core:\n  policy_files: [{', '.join(names)}]\n", encoding="utf-8")
    return load_core_settings(load_config(config, env={}))


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("stop_topic_high: [refund]", "'stop_topic_high': did you mean 'stop_topics_high'"),
        ("topics:\n  refund: {rsik: HIGH}", "topics.refund: "),
        ("cluster_rule: {min_ticket: 4}", "did you mean 'min_tickets'"),
        ("Topics: {}", "did you mean 'topics'"),
        ("escalation: {}", "known are"),
        ("1: x", "unknown key '1'"),
    ],
)
def test_an_unknown_name_stops_the_start(tmp_path: Path, text: str, said: str) -> None:
    with pytest.raises(AdapterConfigError) as caught:
        start(tmp_path, "topics: {general: {risk: LOW}}", text)
    message = str(caught.value)
    assert said in message and "policy_1.yaml" in message and "policy_0.yaml" not in message


def test_own_remarks_and_a_version_are_no_rules(tmp_path: Path) -> None:
    rules = "topics: {general: {risk: LOW}}"
    remarks = "x_owner: support\nversion: 3\ntopics: {general: {x_why: harmless}}\n"
    with_remarks = start(tmp_path, rules, remarks)
    assert with_remarks.policy.model_dump() == start(tmp_path, rules).policy.model_dump()
