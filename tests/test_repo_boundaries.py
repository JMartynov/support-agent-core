"""Functional tests of the repository boundaries.

Those of the plugin run in osticket-ai-bridge (tests/release_test.sh).
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parent
SIBLINGS = [
    "saf-adapter-hs",
    "adapter-osticket",
    "osticket-ai-bridge",
]
#: Stands for the names that a private sibling repository keeps in ``private-names.json``.
PRIVATE_NAMES = {
    "names": [r"acme[\s._-]?desk"],
    "licences": {"acme-config": {"file": "LICENSE", "markers": ["Proprietary Licence"]}},
    "required": {"acme-config": ["README.md"]},
}
PACKAGES = [
    "saf_adapter_sdk",
    "saf_storage_sqlite",
    "saf_core",
    "saf_mcp_server",
    "saf_evals",
    "saf_ticket_sim",
    "saf_testkit",
]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_repo_boundaries", REPO / "scripts" / "check_repo_boundaries.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


B = _load()
IGNORE = shutil.ignore_patterns(
    ".git", ".venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist"
)


@pytest.fixture(scope="module")
def _pristine_core(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    base = tmp_path_factory.mktemp("core")
    pristine = base / "pristine" / "support-agent-core"
    work = base / "ws" / "support-agent-core"
    shutil.copytree(REPO, pristine, ignore=IGNORE)
    shutil.copytree(pristine, work)
    return pristine, work


@pytest.fixture()
def core_copy(
    _pristine_core: tuple[Path, Path], restore_tree: Callable[[Path, Path], None]
) -> Iterator[Path]:
    """A copy of this repository alone in a temporary workspace (siblings are skipped).

    Shared by the tests of this module and restored after each one.
    """
    pristine, work = _pristine_core
    yield work
    restore_tree(pristine, work)


@pytest.fixture()
def private_names(core_copy: Path) -> Iterator[Path]:
    """The private sibling repository next to the copy of the core."""
    folder = core_copy.parent / "acme-config"
    folder.mkdir()
    # This file holds the made-up name itself; ``core_copy`` puts it back.
    (core_copy / "tests" / Path(__file__).name).unlink()
    (folder / "private-names.json").write_text(json.dumps(PRIVATE_NAMES), encoding="utf-8")
    (folder / "LICENSE").write_text("Proprietary Licence\n", encoding="utf-8")
    (folder / "README.md").write_text("# Private\n", encoding="utf-8")
    yield folder
    shutil.rmtree(folder)


def _codes(report: object) -> set[str]:
    return {e["code"] for e in getattr(report, "errors")}  # noqa: B009


def test_tc_02_01_structure_and_boundaries_are_valid() -> None:
    report = B.check(REPO, WORKSPACE)
    assert report.ok, report.errors
    assert "support-agent-core" in report.checked


def test_tc_02_01_copy_without_siblings_is_valid(core_copy: Path) -> None:
    report = B.check(core_copy)
    assert report.ok, report.errors
    assert set(report.skipped) == {*SIBLINGS, "private-names.json"}


def test_private_siblings_are_checked_with_their_own_names(
    core_copy: Path, private_names: Path
) -> None:
    report = B.check(core_copy)
    assert report.ok, report.errors
    assert "acme-config" in report.checked
    (private_names / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    (private_names / "README.md").unlink()
    assert _codes(B.check(core_copy)) == {"LICENSE_MISMATCH", "MISSING_REQUIRED_PATH"}


@pytest.mark.parametrize("module", PACKAGES)
def test_tc_02_02_workspace_packages_import(module: str) -> None:
    expected = "0.7.0" if module == "saf_adapter_sdk" else "0.1.0"  # adapter API 2.0
    assert importlib.import_module(module).__version__ == expected


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
@pytest.mark.parametrize("name", [".env", "agent.db-wal", "state/run_manifest_1.json"])
def test_tc_02_03_runtime_files_are_git_ignored(name: str) -> None:
    repos = [REPO, *(WORKSPACE / s for s in SIBLINGS if (WORKSPACE / s / ".gitignore").is_file())]
    for repo in repos:
        if repo.name == "osticket-ai-bridge" and name != ".env":
            continue  # the PHP bridge has no Python runtime state
        result = subprocess.run(
            ["git", "check-ignore", "-q", "--no-index", name], cwd=repo, check=False
        )
        assert result.returncode == 0, f"{name} is not ignored in {repo.name}"


def _gitleaks_available() -> bool:
    if shutil.which("gitleaks"):
        return True
    if shutil.which("docker") is None:
        return False
    probe = ["docker", "image", "inspect", "ghcr.io/gitleaks/gitleaks:v8.30.1"]
    return subprocess.run(probe, capture_output=True, check=False).returncode == 0


TOKEN = "pat-" + "na1-12345678-abcd-efgh-ijkl-1234567890ab"
# One gitleaks run (one container start) covers every case below: file -> expected to leak?
GITLEAKS_CASES: dict[str, tuple[str, bool]] = {
    "tc0204/leak.txt": (
        f"token = {TOKEN}\nuri = mongodb+srv://admin:" + "RealPass99@cluster0.example.net\n",
        True,
    ),
    "ac0203/leak.txt": ("mongodb+srv://user:" + "pass@db.example\n", True),
    "ph1/cfg.txt": ("mongodb://app:REPLACE_ME@db.example\n", False),
    "ph2/cfg.txt": ("mongodb://app:<password>@db.example\n", False),
    "ph3/cfg.txt": ("mongodb://app:${MONGO_PASSWORD}@db.example\n", False),
    "fake/tests/data.txt": ("mongodb://admin:" + "FAKE_Pass987!@db.example.test\n", False),
    "real-in-tests/tests/data.txt": (f"t = {TOKEN}\n", True),
    "sneaky/tests/data.txt": ("mongodb://bob:" + "realsecretFAKE_x@db.example\n", True),
}


@pytest.fixture(scope="module")
def gitleaks_findings(tmp_path_factory: pytest.TempPathFactory) -> dict[str, set[str]]:
    """Rule IDs found per case file, from a single gitleaks dir scan."""
    if not _gitleaks_available():
        pytest.skip("gitleaks (binary or docker image) not available; runs in CI")
    scan = tmp_path_factory.mktemp("gitleaks") / "scan"
    for rel, (content, _) in GITLEAKS_CASES.items():
        target = scan / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    shutil.copy(REPO / ".gitleaks.toml", scan / ".gitleaks.toml")
    report = scan / "report.json"
    if shutil.which("gitleaks"):
        cmd = ["gitleaks", "dir", str(scan), "--config", str(scan / ".gitleaks.toml")]
        cmd += ["--report-format", "json", "--report-path", str(report), "--no-banner"]
    else:
        cmd = ["docker", "run", "--rm", "-v", f"{scan}:/scan", "ghcr.io/gitleaks/gitleaks:v8.30.1"]
        cmd += ["dir", "/scan", "--config", "/scan/.gitleaks.toml"]
        cmd += ["--report-format", "json", "--report-path", "/scan/report.json"]
    subprocess.run(cmd, capture_output=True, text=True, check=False)
    findings: dict[str, set[str]] = {rel: set() for rel in GITLEAKS_CASES}
    for item in json.loads(report.read_text(encoding="utf-8")):
        rel = item["File"].replace("\\", "/").split("scan/", 1)[-1]
        findings.setdefault(rel, set()).add(item["RuleID"])
    return findings


@pytest.mark.parametrize("case", sorted(GITLEAKS_CASES))
def test_tc_02_04_gitleaks_cases(gitleaks_findings: dict[str, set[str]], case: str) -> None:
    """Real-looking secrets fail; placeholders and anchored FAKE_ pass."""
    should_leak = GITLEAKS_CASES[case][1]
    assert bool(gitleaks_findings[case]) is should_leak, gitleaks_findings


def test_tc_02_04_expected_rules_fire(gitleaks_findings: dict[str, set[str]]) -> None:
    assert gitleaks_findings["tc0204/leak.txt"] >= {
        "hubspot-private-app-token",
        "mongodb-uri-with-password",
    }
    assert "mongodb-uri-with-password" in gitleaks_findings["ac0203/leak.txt"]


def test_tc_02_05_php_in_core_is_blocked(core_copy: Path) -> None:
    (core_copy / "packages" / "test.php").write_text("<?php echo 1;\n", encoding="utf-8")
    assert "GPL_PHP_LEAK_IN_CORE" in _codes(B.check(core_copy))
    assert B.main(["--root", str(core_copy)]) == 1


def test_tc_02_06_private_fixture_in_core_is_blocked(core_copy: Path, private_names: Path) -> None:
    (core_copy / "fixtures" / "acmedesk_suite_v1.jsonl").write_text("{}\n", encoding="utf-8")
    assert "PRIVATE_FIXTURE_IN_PUBLIC_REPO" in _codes(B.check(core_copy))


def test_tc_02_07_licences_match_expectations() -> None:
    report = B.check(REPO, WORKSPACE)
    assert not {"LICENSE_MISSING", "LICENSE_MISMATCH"} & _codes(report)
    assert "MIT License" in (REPO / "LICENSE").read_text(encoding="utf-8")


def test_tc_02_07_wrong_core_licence_is_detected(core_copy: Path) -> None:
    (core_copy / "LICENSE").write_text("Apache License\nVersion 2.0\n", encoding="utf-8")
    assert "LICENSE_MISMATCH" in _codes(B.check(core_copy))


def test_adr_012_adapter_package_in_core_is_blocked(core_copy: Path) -> None:
    pkg = core_copy / "packages" / "saf-adapter-hs" / "src" / "saf_adapter_hs"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    assert "ADAPTER_CODE_IN_CORE" in _codes(B.check(core_copy))


def test_adr_012_core_naming_an_adapter_is_blocked(core_copy: Path) -> None:
    module = core_copy / "packages" / "core" / "src" / "saf_core" / "loader.py"
    module.write_text("import saf_adapter_osticket\n", encoding="utf-8")
    assert "ADAPTER_CODE_IN_CORE" in _codes(B.check(core_copy))


def test_pro_import_in_core_is_blocked(core_copy: Path) -> None:
    module = core_copy / "packages" / "core" / "src" / "saf_core" / "extra.py"
    module.write_text("from saf_pro_rag import search\n", encoding="utf-8")
    assert "PRO_IMPORT_IN_CORE" in _codes(B.check(core_copy))


def test_allow_marker_outside_tests_is_blocked(core_copy: Path) -> None:
    marker = "gitleaks" + ":allow"
    (core_copy / "scripts" / "tool.py").write_text(f"X = 1  # {marker}\n", encoding="utf-8")
    assert "GITLEAKS_ALLOW_OUTSIDE_TESTS" in _codes(B.check(core_copy))


def test_missing_required_path_is_reported(core_copy: Path) -> None:
    (core_copy / "SECURITY.md").unlink()
    assert "MISSING_REQUIRED_PATH" in _codes(B.check(core_copy))


@pytest.mark.parametrize("name", ["x.PHP", "view.phtml", "old.Php5"])
def test_php_suffix_variants_in_core_are_blocked(core_copy: Path, name: str) -> None:
    (core_copy / "packages" / name).write_text("<?php echo 1;\n", encoding="utf-8")
    assert "GPL_PHP_LEAK_IN_CORE" in _codes(B.check(core_copy))


@pytest.mark.parametrize(
    "name",
    ["AcmeDesk-suite_v1.jsonl", "acme_desk_kb.csv", "hubspot-sandbox.yml", "x_crm_context.py"],
)
def test_private_file_name_variants_are_blocked(
    core_copy: Path, private_names: Path, name: str
) -> None:
    (core_copy / "fixtures" / name).write_text("{}\n", encoding="utf-8")
    assert "PRIVATE_FIXTURE_IN_PUBLIC_REPO" in _codes(B.check(core_copy))


def _write(root: Path, rel: str, content: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def test_private_settings_file_is_named_only_in_docs(core_copy: Path, private_names: Path) -> None:
    line = "CONFIG = '../internal/config/hubspot_" + "sandbox.yaml'\n"
    _write(core_copy, "docs/note.md", line)
    assert B.check(core_copy).ok
    _write(core_copy, "scripts/run.py", line)
    assert _codes(B.check(core_copy)) == {"PRIVATE_FIXTURE_IN_PUBLIC_REPO"}


@pytest.mark.parametrize(
    ("rel", "content"),
    [
        ("fixtures/kb.csv", "id,title\n1,Acme Desk connection\n"),
        ("tests/data/case.json", '{"suite": "acmedesk_suite_v1"}\n'),
        ("docs/note.md", "Runs of Acme Desk\n"),
        ("README.md", "Runs of Acme Desk\n"),
        ("scripts/a.py", 'def a() -> None:\n    """For example "Acme\n    Desk. Version 2"."""\n'),
        ("scripts/b.py", "# Made for Acme\n#   Desk\n"),
        ("docs/quote.md", "> Made for Acme\r\n> Desk\n"),
    ],
)
def test_private_names_are_blocked_everywhere(
    core_copy: Path, private_names: Path, rel: str, content: str
) -> None:
    _write(core_copy, rel, content)
    assert _codes(B.check(core_copy)) == {"PRIVATE_NAME_IN_PUBLIC_REPO"}


def test_private_names_in_another_public_repository_are_blocked(
    core_copy: Path, private_names: Path
) -> None:
    sibling = core_copy.parent / "adapter-osticket"
    try:
        _write(sibling, "docs/note.md", "Acme Desk\n")
        assert "PRIVATE_NAME_IN_PUBLIC_REPO" in _codes(B.check(core_copy))
    finally:
        shutil.rmtree(sibling)


@pytest.mark.parametrize(
    "line",
    ["import os, saf_pro_rag\n", "import saf_pro_ui as ui\n", "from pro_worker.x import y\n"],
)
def test_pro_import_variants_are_blocked(core_copy: Path, line: str) -> None:
    module = core_copy / "packages" / "core" / "src" / "saf_core" / "extra.py"
    module.write_text(line, encoding="utf-8")
    assert "PRO_IMPORT_IN_CORE" in _codes(B.check(core_copy))


@pytest.mark.parametrize("dirname", ["hubspot-adapter", "adapter-zendesk", "osticket"])
def test_adapter_like_package_dirs_are_blocked(core_copy: Path, dirname: str) -> None:
    pkg = core_copy / "packages" / dirname / "src"
    pkg.mkdir(parents=True)
    (pkg / "x.py").write_text("X = 1\n", encoding="utf-8")
    assert "ADAPTER_CODE_IN_CORE" in _codes(B.check(core_copy))


@pytest.mark.parametrize("line", ["import hubspot\n", 'if system == "osticket":\n    pass\n'])
def test_helpdesk_names_in_core_code_are_blocked(core_copy: Path, line: str) -> None:
    module = core_copy / "packages" / "core" / "src" / "saf_core" / "router.py"
    module.write_text(line, encoding="utf-8")
    assert "ADAPTER_CODE_IN_CORE" in _codes(B.check(core_copy))


@pytest.mark.parametrize("rel", ["docs/how.md", "pyproject.toml", ".env.example", "data/x.csv"])
def test_allow_marker_in_any_file_outside_tests_is_blocked(core_copy: Path, rel: str) -> None:
    target = core_copy / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("key = 1  # gitleaks" + ":allow\n", encoding="utf-8")
    assert "GITLEAKS_ALLOW_OUTSIDE_TESTS" in _codes(B.check(core_copy))


def _testkit_codes(root: Path) -> set[str]:
    """Only the two testkit rules (the whole check reads every file again for each case)."""
    report = B.Report()
    B.check_testkit_is_neutral(root, report)
    B.check_product_without_testkit(root, report)
    return _codes(report)


def test_the_whole_check_applies_the_testkit_rules(core_copy: Path) -> None:
    (core_copy / "packages" / "testkit" / "notes.md").write_text("osTicket\n", encoding="utf-8")
    module = core_copy / "packages" / "core" / "src" / "saf_core" / "extra.py"
    module.write_text("import saf_testkit\n", encoding="utf-8")
    assert _codes(B.check(core_copy)) == {"NAME_IN_TESTKIT", "TESTKIT_IN_PRODUCT"}


@pytest.mark.parametrize(
    ("rel", "content"),
    [
        ("src/saf_testkit/extra.py", "KEY = 'HUBSPOT_KEY'\n"),
        ("tests/test_extra.py", "# the osTicket case\n"),
        ("tests/data/run.json", '{"tool": "zammad"}\n'),
        ("README.md", "Used by saf-adapter-hs.\n"),
        ("tests/data/osticket_run.json", "{}\n"),
        ("dist/notes.txt", "HubSpot\n"),
        ("notes.md", "Read it in Hub Spot.\n"),
        ("notes.md", "an os-ticket stand\n"),
        ("notes.md", "import ai_bridge\n"),
        ("notes.md", "hs_pipeline_stage\n"),
    ],
)
def test_helpdesk_or_product_names_in_the_testkit_are_blocked(
    core_copy: Path, rel: str, content: str
) -> None:
    target = core_copy / "packages" / "testkit" / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    assert "NAME_IN_TESTKIT" in _testkit_codes(core_copy)


def test_private_names_in_the_testkit_are_blocked(core_copy: Path, private_names: Path) -> None:
    (core_copy / "packages" / "testkit" / "notes.md").write_text("Acme Desk\n", encoding="utf-8")
    assert _codes(B.check(core_copy)) == {"NAME_IN_TESTKIT", "PRIVATE_NAME_IN_PUBLIC_REPO"}


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_names_in_a_utf_16_file_of_the_testkit_are_blocked(core_copy: Path, encoding: str) -> None:
    (core_copy / "packages" / "testkit" / "run.log").write_text("osTicket\n", encoding=encoding)
    assert "NAME_IN_TESTKIT" in _testkit_codes(core_copy)


def test_names_in_a_large_file_of_the_testkit_are_blocked(core_copy: Path) -> None:
    text = "x" * B.MAX_TEXT_BYTES + "\nosTicket\n"
    (core_copy / "packages" / "testkit" / "run.log").write_text(text, encoding="utf-8")
    assert "NAME_IN_TESTKIT" in _testkit_codes(core_copy)


def test_ordinary_words_in_the_testkit_are_allowed(core_copy: Path) -> None:
    text = "Two photos ticket holders sent; the github spot check; an AI-written bridge.\n"
    (core_copy / "packages" / "testkit" / "notes.md").write_text(text, encoding="utf-8")
    assert _testkit_codes(core_copy) == set()


@pytest.mark.parametrize(
    "line",
    [
        "import saf_testkit\n",
        "import os, saf_testkit.driver as d\n",
        "def f() -> None:\n    from saf_testkit import driver\n",
        'importlib.import_module("saf_testkit.driver")\n',
        'COMMAND = ["python", "-m", "saf_testkit.driver"]\n',
    ],
)
@pytest.mark.parametrize("package", ["core/src/saf_core", "mcp-server/src/saf_mcp_server"])
def test_the_product_must_not_import_the_testkit(core_copy: Path, package: str, line: str) -> None:
    (core_copy / "packages" / package / "extra.py").write_text(line, encoding="utf-8")
    assert "TESTKIT_IN_PRODUCT" in _testkit_codes(core_copy)


def test_a_tests_folder_inside_the_product_is_shipped_and_checked(core_copy: Path) -> None:
    folder = core_copy / "packages" / "core" / "src" / "saf_core" / "tests"
    folder.mkdir()
    (folder / "x.py").write_text("import saf_testkit  # osTicket\n", encoding="utf-8")
    assert _codes(B.check(core_copy)) == {"TESTKIT_IN_PRODUCT", "ADAPTER_CODE_IN_CORE"}


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("extra.pyi", "from saf_testkit import driver\n"),
        ("extra.pyw", "import saf_testkit\n"),
        ("run.yaml", "command: python -m saf_testkit.driver\n"),
        ("run.yml", "command: python -m saf_testkit.driver\n"),
        ("setup.cfg", "[options]\ninstall_requires = saf-testkit\n"),
    ],
)
def test_other_product_files_must_not_use_the_testkit(
    core_copy: Path, name: str, content: str
) -> None:
    (core_copy / "packages" / "core" / name).write_text(content, encoding="utf-8")
    assert "TESTKIT_IN_PRODUCT" in _testkit_codes(core_copy)


@pytest.mark.parametrize("name", ["claude-agent-sdk", "claude_agent_sdk>=0.1"])
def test_the_product_must_not_require_the_test_client(core_copy: Path, name: str) -> None:
    path = core_copy / "packages" / "core" / "pyproject.toml"
    text = path.read_text(encoding="utf-8")
    assert "dependencies = [" in text
    text = text.replace("dependencies = [", f'dependencies = ["{name}",', 1)
    path.write_text(text, encoding="utf-8")
    assert _testkit_codes(core_copy) == {"TEST_CLIENT_IN_PRODUCT"}


@pytest.mark.parametrize(
    ("rel", "old", "new"),
    [
        ("packages/core/pyproject.toml", "dependencies = [", 'dependencies = ["saf-testkit",'),
        ("packages/core/pyproject.toml", "dependencies = [", 'dependencies = ["saf.testkit",'),
        ("packages/core/pyproject.toml", "dependencies = [", 'dependencies = ["saf--testkit",'),
        (
            "packages/ticket-sim/pyproject.toml",
            'agent = ["saf-core"]',
            'agent = ["saf-core", "saf_testkit>=0.1"]',
        ),
        ("pyproject.toml", 'dependencies = ["', 'dependencies = ["saf-testkit", "'),
    ],
)
def test_the_product_must_not_require_the_testkit(
    core_copy: Path, rel: str, old: str, new: str
) -> None:
    path = core_copy / rel
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    assert "TESTKIT_IN_PRODUCT" in _testkit_codes(core_copy)


def test_tests_and_the_development_group_may_use_the_testkit(core_copy: Path) -> None:
    probe = core_copy / "packages" / "core" / "tests" / "test_probe.py"
    probe.write_text("from saf_testkit import driver\n", encoding="utf-8")
    assert '"saf-testkit",' in (core_copy / "pyproject.toml").read_text(encoding="utf-8")
    assert "TESTKIT_IN_PRODUCT" not in _testkit_codes(core_copy)


def test_allow_marker_in_sibling_repo_is_blocked(core_copy: Path) -> None:
    """Uses a minimal fake sibling, so it also runs where only the core is checked out."""
    workspace = core_copy.parent
    sibling = workspace / "saf-adapter-hs"
    try:
        for rel in B.REQUIRED_PATHS["saf-adapter-hs"]:
            (sibling / rel).parent.mkdir(parents=True, exist_ok=True)
            (sibling / rel).write_text("", encoding="utf-8")
        shutil.copy(core_copy / "LICENSE", sibling / "LICENSE")
        (sibling / "src" / "leak.py").write_text("T = 'x'  # gitleaks" + ":allow\n", "utf-8")
        report = B.check(core_copy, workspace)
        assert any(
            e["code"] == "GITLEAKS_ALLOW_OUTSIDE_TESTS" and e["file"].startswith("saf-adapter-hs/")
            for e in report.errors
        ), report.errors
    finally:
        shutil.rmtree(sibling, ignore_errors=True)
