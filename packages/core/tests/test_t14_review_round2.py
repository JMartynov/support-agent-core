"""T-14 review round 2: regression tests (they fail on 9b0845c).

R2-1 version strings such as ``mongosh@2.1.0`` in the rubric are not e-mail addresses (they must
not stop the runner at start-up); real addresses are still refused. Minors: a partial
``tier_by_purpose`` merges over the defaults; the single-client Ollama block honours
``local_hosts``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from core_testkit import Harness, rule_based, settings
from saf_core.llm_router.contracts import LLMError, LLMRequest, Purpose
from saf_core.llm_router.prompt_layout import PrefixLeakError, check_static_parts
from saf_core.llm_router.router import LLMRouter, build_llm_router, create_llm_client


# ------------------------------------------------------------------ R2-1
@pytest.mark.parametrize(
    "text", ["x@1.2.3", "Requires mongosh@2.1.0 or later", "mongodb-driver@4.11.1", "pkg@v2.0"]
)
def test_r2_1_version_strings_are_not_email_addresses(text: str) -> None:
    check_static_parts(("rules", text))  # no PrefixLeakError


@pytest.mark.parametrize("text", ["support@example.test", "Mail a.b+c@sub.example.com today"])
def test_r2_1_real_email_addresses_are_still_refused(text: str) -> None:
    with pytest.raises(PrefixLeakError):
        check_static_parts(("rules", text))


def test_r2_1_rubric_with_a_version_string_starts_the_runner(tmp_path: Path) -> None:
    rubric = "Ask for the shell version, e.g. mongosh@2.1.0 or mongodb-driver@4.11.1."
    h = Harness(tmp_path, [], rule_based(), core=settings(rubric=rubric))
    assert h.runner.kill_switch is None


# ------------------------------------------------------------------ minors
def _upstream(model: str) -> dict[str, str]:
    return {"provider": "ollama", "model": model}


def test_r2_partial_tier_by_purpose_merges_over_the_defaults() -> None:
    router = build_llm_router(
        {
            "tiers": {"fast": [_upstream("small")], "reasoning": [_upstream("large")]},
            "tier_by_purpose": {"triage": "reasoning"},
        }
    )
    assert isinstance(router, LLMRouter)

    def tier(purpose: Purpose) -> str:
        return router.tier_for(LLMRequest(purpose, ("rules",), "ticket"))

    assert (tier("triage"), tier("investigate"), tier("draft")) == (
        "reasoning",
        "fast",
        "reasoning",
    )


def test_r2_single_client_ollama_honours_local_hosts() -> None:
    block = {"provider": "ollama", "model": "m", "base_url": "http://ollama:11434"}
    with pytest.raises(LLMError):
        create_llm_client(block)
    assert create_llm_client({**block, "local_hosts": ["ollama"]}).model_id == "m"
