"""The sample tickets in a checkout; scripts/check_clean_install.py checks the packages."""

from __future__ import annotations

from pathlib import Path

import pytest
from saf_adapter_sdk.samples import ARTICLES, TICKETS, sample_file

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize("name", [TICKETS, ARTICLES])
def test_a_checkout_uses_the_files_in_fixtures(name: str) -> None:
    assert sample_file(name) == ROOT / "fixtures" / name
    assert sample_file(name).is_file()


def test_other_names_are_refused() -> None:
    with pytest.raises(ValueError, match="unknown sample file"):
        sample_file("../secrets.jsonl")
