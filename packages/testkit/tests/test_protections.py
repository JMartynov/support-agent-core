"""The command that takes protections out, on a small made-up repository."""

from __future__ import annotations

from pathlib import Path

import pytest
from saf_testkit import protections

ENTRY = """
[[protection]]
name = "limit"
file = "src/shop.py"
find = "if amount > 5:"
replace = "if False:"
test = "tests/test_shop.py::{test}"
"""


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    files = {
        "src/shop.py": "def pay(amount):\n    if amount > 5:\n        raise ValueError\n",
        "tests/test_shop.py": (
            "import pytest\nfrom shop import pay\n\n"
            "def test_limit():\n    with pytest.raises(ValueError):\n        pay(6)\n\n"
            "@pytest.fixture\ndef paid():\n    with pytest.raises(ValueError):\n        pay(6)\n\n"
            "def test_setup(paid):\n    pass\n\n"
            "def test_weak():\n    pay(1)\n\ndef test_broken():\n    assert False\n"
        ),
        "tests/protections.toml": ENTRY.format(test="test_limit"),
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def _run(shop: Path, *more: str) -> int:
    return protections.main(["--repo", str(shop), *more])


def test_a_good_test_fails_without_the_protection(
    shop: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = (shop / "src/shop.py").read_text(encoding="utf-8")
    assert _run(shop) == 0
    assert "limit: tests/test_shop.py::test_limit failed" in capsys.readouterr().out
    assert (shop / "src/shop.py").read_text(encoding="utf-8") == before


@pytest.mark.parametrize(
    ("test", "why"),
    [
        ("test_weak", "PASSES WITHOUT"),
        ("test_broken", "even with the protection"),
        ("test_gone", "even with the protection"),
        ("test_setup", "did not run without the protection"),
    ],
)
def test_a_weak_or_broken_test_is_named(
    shop: Path, capsys: pytest.CaptureFixture[str], test: str, why: str
) -> None:
    (shop / protections.LIST).write_text(ENTRY.format(test=test), encoding="utf-8")
    assert _run(shop) == 1
    assert why in capsys.readouterr().out


@pytest.mark.parametrize(
    "text",
    ["", ENTRY * 2, ENTRY.replace("amount > 5", "amount > 7"), ENTRY.replace("find", "look")],
)
def test_a_list_that_does_not_fit_is_refused(shop: Path, text: str) -> None:
    (shop / protections.LIST).write_text(text.replace("{test}", "test_limit"), encoding="utf-8")
    assert _run(shop) == 2
    assert _run(shop, "--only", "unknown") == 2


def test_the_list_of_this_repository_fits_the_code() -> None:
    root = Path(__file__).resolve().parents[3]
    found = protections.read(root)
    assert 5 <= len(found) <= 8
    threats = (root / "docs" / "threats.md").read_text(encoding="utf-8")
    assert [one.test for one in found if one.test not in threats] == []
