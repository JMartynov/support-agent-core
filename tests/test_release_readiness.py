"""What must be true before a release.

The archive of the PHP plugin is tested by ``tests/release_test.sh`` in osticket-ai-bridge, the
skills and client configs by ``packages/mcp-server/tests/test_t10_skills_configs.py``. The clean
installation itself builds every package and takes a while: ``scripts/check_clean_install.py``.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))  # check_clean_install imports build_packages


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


BUILD, INSTALL, RELEASE = (
    _load(n) for n in ("build_packages", "check_clean_install", "check_release")
)
README = (ROOT / "README.md").read_text(encoding="utf-8")


@pytest.fixture()
def repository(tmp_path: Path) -> Path:
    for name in ("LICENSE", "README.md", "SECURITY.md", "CHANGELOG.md"):
        (tmp_path / name).write_text("text\n", encoding="utf-8")
    return tmp_path


def test_tc_11_03_this_repository_has_no_errors() -> None:
    report = RELEASE.check(ROOT)
    assert report["ok"], report["errors"]


def test_tc_11_04_the_readme_has_the_required_parts() -> None:
    for heading in ("Quick start", "Security and privacy", "Disclaimer", "Licence"):
        assert f"\n## {heading}\n" in README


def test_the_readme_installs_only_from_files() -> None:
    """Our names are not on a package index: a command with a bare name could fetch foreign code."""
    blocks = "\n".join(re.findall(r"```bash\n(.*?)```", README, re.S))
    installs = [line for line in blocks.splitlines() if "install" in line or "uvx" in line]
    assert installs
    for line in installs:
        assert BUILD.LIST in line and "./saf_adapter_" in line, line
        assert not re.search(r"\ssaf[-_][\w-]+(?:\s|$)(?<!\.txt)", line), line


def test_no_document_fetches_our_packages_by_name() -> None:
    command = re.compile(
        r"(?:uvx|uv tool install|pip install)\b[^\n]*?[\s\"]saf[-_][\w-]+(?![\w.-])"
    )
    internal = re.compile(r"docs/(tickets/|triage-kit/|run-order|backlog)")
    pages = [*RELEASE.files(ROOT, ".md"), *RELEASE.files(ROOT / "docs", ".json")]
    found = [
        name
        for page in pages
        if not internal.match(name := page.relative_to(ROOT).as_posix())
        and command.search(page.read_text(encoding="utf-8"))
    ]
    assert len(pages) > 20 and not found


@pytest.mark.parametrize(
    "text",
    [
        "[x](docs/no.md)",
        "[x](../outside.md)",
        "[x](<docs/no.md>)",
        '[x](no.md "title")',
        "[x][1]\n\n[1]: docs/no.md",
        '<a href="no.md">x</a>',
        '<img alt="x" src="no.png">',
        "[x](#nowhere)",
        "[x](SECURITY.md#nowhere)",
    ],
)
def test_tc_11_04_a_broken_link_is_found(repository: Path, text: str) -> None:
    (repository / "README.md").write_text(f"{text}\n", encoding="utf-8")
    report = RELEASE.check(repository)
    assert not report["ok"] and report["status"] == "NOT_READY"


def test_tc_11_04_code_and_other_addresses_are_no_links_to_files(repository: Path) -> None:
    text = (
        "# A part: x!\n[a](https://example.org/x) [b](#a-part-x) `[c](no.md)`\n"
        "```md\n[d](no.md)\n```\n[e](LICENSE)\n"
    )
    (repository / "README.md").write_text(text, encoding="utf-8")
    assert RELEASE.check(repository)["errors"] == []


@pytest.mark.parametrize("marker", RELEASE.MARKERS)
def test_tc_11_05_an_open_field_blocks_only_the_publication(repository: Path, marker: str) -> None:
    (repository / "README.md").write_text(f"Tell us: {marker} [n]({marker})\n", encoding="utf-8")
    draft = RELEASE.check(repository)
    assert draft["ok"] and draft["status"] == "BLOCKED_OWNER_ACTION"
    assert not RELEASE.check(repository, strict=True)["ok"]
    assert RELEASE.main(["--root", str(repository)]) == 0
    assert RELEASE.main(["--root", str(repository), "--strict-publish"]) == 1


def test_tc_11_05_open_items_before_the_first_invoice_do_not_block(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(RELEASE.release_evidence, "problems", lambda root: [])
    checklist = repository / RELEASE.CHECKLIST
    checklist.parent.mkdir(parents=True)
    later = "## 4. Before the first paid invoice\n\n- [ ] OWNER_REQUIRED: VAT\n"
    checklist.write_text(later, encoding="utf-8")
    assert RELEASE.check(repository, strict=True)["ok"]
    checklist.write_text(f"- [ ] OWNER_REQUIRED: Impressum\n{later}", encoding="utf-8")
    assert len(RELEASE.check(repository, strict=True)["owner_required"]) == 1


def test_the_real_checklist_separates_release_and_invoice() -> None:
    path = ROOT / RELEASE.CHECKLIST
    if not path.is_file():
        pytest.skip("not part of the public copy")
    assert len(RELEASE.LATER.findall(path.read_text(encoding="utf-8"))) == 1


def test_tc_11_07_the_start_message_names_the_disclaimer() -> None:
    from saf_mcp_server.server import BANNER

    assert "Disclaimer" in BANNER and "http" not in BANNER


def test_the_readme_offers_nothing_for_money_and_collects_no_addresses() -> None:
    """Owner's decision of 2026-12-27: free and non-commercial, no offer and no form."""
    assert not re.search(r"\bPro\b", README) and not [m for m in RELEASE.MARKERS if m in README]


def test_every_package_carries_the_licence() -> None:
    licence = (ROOT / "LICENSE").read_text(encoding="utf-8")
    for project in (ROOT / "packages").glob("*/pyproject.toml"):
        assert (project.parent / "LICENSE").read_text(encoding="utf-8") == licence, project


def test_the_packages_do_not_overwrite_a_folder(tmp_path: Path) -> None:
    (tmp_path / "mine.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(SystemExit, match="is not empty"):
        BUILD.build(tmp_path)


def test_the_first_ticket_is_read_from_the_table() -> None:
    assert INSTALL._first_ticket("ticket id  case\n        7  gen_01\n        8  gen_02\n") == "7"
    with pytest.raises(INSTALL.CheckError):
        INSTALL._first_ticket("nothing\n")
