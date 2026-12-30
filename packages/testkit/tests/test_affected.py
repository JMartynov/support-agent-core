"""The selection of affected tests, on small made-up repositories."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from saf_testkit.affected.changes import Change
from saf_testkit.affected.cli import choose, main
from saf_testkit.affected.graph import Graph
from saf_testkit.affected.project import load
from saf_testkit.affected.run import run, split
from saf_testkit.affected.select import Selector
from saf_testkit.affected.times import expected, load_times, save_times

ROOT = Path(__file__).resolve().parents[3]
SETTINGS = """
[project]
name = "shop"
[project.scripts]
shop-server = "shop.server:main"
[project.entry-points."shop.plugins"]
paper = "shop.paper:Plugin"
[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
[tool.saf-affected]
always = ["tests/test_boundary.py"]
everything = ["src/shop/contract.py"]
"""
FILES = {
    "pyproject.toml": SETTINGS,
    "README.md": "text\n",
    "docs/rules/one.md": "text\n",
    "docs/lonely.md": "text\n",
    "src/shop/__init__.py": "from .price import price\nfrom .stock import stock\n",
    "src/shop/price.py": "def price():\n    return 1\n",
    "src/shop/stock.py": "from .tax import tax\n\ndef stock():\n    return tax()\n",
    "src/shop/tax.py": "def tax():\n    return 2\n",
    "src/shop/server.py": "from .stock import stock\n\ndef main():\n    stock()\n",
    "src/shop/message.py": "HINT = 'start it with shop-server --help'\n",
    "tests/test_message.py": "import shop.message\n",
    "tests/test_shell.py": "LINE = 'uv run shop-server --help'\n",
    "src/shop/paper.py": "class Plugin: ...\n",
    "src/shop/loader.py": "GROUP = 'shop.plugins'\n",
    "src/shop/contract.py": "",
    "src/shop/unused.py": "",
    "src/shop/table.py": "NAME = 'rates.csv'\n",
    "src/shop/data/rates.csv": "1\n",
    "src/shop/data/orphan.bin": "1\n",
    "tests/helper.py": "from shop.tax import tax\n",
    "tests/data/case.json": "{}\n",
    "tests/test_boundary.py": "def test_b():\n    pass\n",
    "tests/test_price.py": "from shop import price\n\ndef test_p():\n    assert price() == 1\n",
    "tests/test_stock.py": "from shop import stock\n",
    "tests/test_helper.py": "import helper\n",
    "tests/test_command.py": "COMMAND = ['shop-server', '--help']\n",
    "tests/test_module.py": "COMMAND = ['-m', 'shop.server']\n",
    "tests/test_plugin.py": "from shop.loader import GROUP\n",
    "tests/test_table.py": "import shop.table\n",
    "tests/test_case.py": "from pathlib import Path\nD = Path(__file__).parent / 'data'\n",
    "tests/test_docs.py": "D = ('docs', '*.md')\nROWS = {'rules': 1}\n",
    "tests/test_words.py": '"""Says shop.tax in its docstring only."""\nROWS = {"rules": 1}\n',
    "tests/conftest.py": """
import pytest
import shop.paper

@pytest.fixture
def sheet():
    return shop.paper.Plugin()
""",
    "tests/test_sheet.py": "def test_s(sheet):\n    pass\n",
    "tests/test_one_rule.py": "D = ('docs', 'rules', 'two.md')\n",
    "tests/test_hint.py": "HINT = 'see docs/rules/one.md for help'\n",
    "tests/sub/conftest.py": """
import pytest
import shop.tax

@pytest.fixture(autouse=True)
def rate(): ...
""",
    "tests/sub/test_below.py": "def test_x():\n    pass\n",
    "tests/test_scan.py": "from pathlib import Path\nP = Path('src').rglob('*.py')\n",
    "tests/test_walk.py": "import pkgutil\nimport shop\nM = pkgutil.walk_packages(shop.__path__)\n",
}


def _git(repo: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    command = ["git", "-C", str(repo), *identity, *args]
    subprocess.run(command, check=True, capture_output=True)  # noqa: S603


def _repo(folder: Path, files: dict[str, str]) -> Path:
    folder.mkdir(parents=True)
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(folder, "init", "-q", "-b", "main")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "base")
    return folder


@pytest.fixture(scope="session")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _repo(tmp_path_factory.mktemp("template") / "shop", FILES)


@pytest.fixture
def repo(tmp_path: Path, template: Path) -> Path:
    return shutil.copytree(template, tmp_path / "shop")


def _change(repo: Path, *names: str) -> None:
    for name in names:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{path.read_text('utf-8') if path.exists() else ''}\n# changed\n", "utf-8")


def _selected(repo: Path) -> set[str]:
    return _selected_from(repo, "main")


def _selected_from(repo: Path, base: str) -> set[str]:
    selection, _ = choose(repo, base)
    assert selection.everything is None, selection.everything
    return {name.removeprefix("tests/test_").removesuffix(".py") for name in selection.tests}


@pytest.mark.parametrize(
    ("changed", "tests"),
    [
        # a name that the package only passes on leads to its own module, not to the others
        ("src/shop/price.py", {"price", "walk", "scan"}),
        ("src/shop/stock.py", {"stock", "command", "module", "walk", "scan", "shell"}),
        ("src/shop/tax.py", {"stock", "command", "module", "helper", "walk", "scan", "shell",
                             "tests/sub/test_below"}),
        ("src/shop/__init__.py", {"price", "stock", "command", "module", "walk", "scan", "table",
                                  "plugin", "sheet", "shell", "message",
                                  "helper", "tests/sub/test_below"}),
        ("src/shop/server.py", {"command", "module", "walk", "scan", "shell"}),
        # found through the name of the entry-point group
        ("src/shop/paper.py", {"plugin", "walk", "scan", "sheet"}),
        ("src/shop/data/rates.csv", {"table", "walk"}),
        ("tests/helper.py", {"helper", "scan"}),
        ("tests/test_price.py", {"price", "scan"}),
        ("tests/test_new.py", {"new", "scan"}),
        ("tests/data/case.json", {"case"}),
        ("docs/rules/one.md", {"docs"}),
        ("README.md", {"docs"}),
    ],
)  # fmt: skip
def test_the_tests_that_reach_a_change(repo: Path, changed: str, tests: set[str]) -> None:
    _change(repo, changed)
    names = {n.removesuffix(".py") for n in _selected(repo)}
    assert names == tests | {"boundary"}


@pytest.mark.parametrize(
    "changed",
    [
        "pyproject.toml", "uv.lock", "conftest.py", ".github/workflows/ci.yml",
        "src/shop/contract.py", "src/shop/data/orphan.bin", "settings.yaml",
        "src/saf_testkit/affected/graph.py",
    ],
)  # fmt: skip
def test_everything_runs_when_the_effect_is_not_known(repo: Path, changed: str) -> None:
    _change(repo, "src/shop/price.py", changed)
    selection, _ = choose(repo, "main")
    assert selection.everything and changed in selection.everything
    assert len(selection.tests) == selection.total == 19


def test_a_module_that_only_a_walk_reaches_is_no_gap(repo: Path) -> None:
    (repo / "tests/test_walk.py").unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "no walk")
    _git(repo, "branch", "-f", "old")
    _change(repo, "src/shop/unused.py")
    selection, _ = choose(repo, "old")
    assert selection.everything == "no test is known to reach src/shop/unused.py"


def test_a_deleted_or_renamed_module_runs_everything(repo: Path) -> None:
    (repo / "src/shop/tax.py").rename(repo / "src/shop/duty.py")
    selection, _ = choose(repo, "main")
    assert selection.everything == "src/shop/tax.py is deleted or renamed"


def test_a_deleted_test_needs_no_run_but_is_named(repo: Path) -> None:
    (repo / "tests/test_price.py").unlink()
    assert _selected(repo) == {"boundary"}
    notes = choose(repo, "main")[0].notes
    assert notes == ["the test file tests/test_price.py is deleted: is that intended?"]


@pytest.mark.parametrize("line", ["import tools", "from tools import x", "import far.tools"])
def test_a_helper_that_no_known_folder_leads_to_runs_everything(repo: Path, line: str) -> None:
    """pytest puts more folders on the path than its settings name, so the test itself works."""
    (repo / "tests/far").mkdir()
    (repo / "tests/far/tools.py").write_text("x = 1\n", "utf-8")
    (repo / "tests/sub/test_far.py").write_text(f"{line}\n", "utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "helper")
    _git(repo, "branch", "-f", "now")
    _change(repo, "src/shop/price.py")
    why = choose(repo, "now")[0].everything
    assert why and "tests/sub/test_far.py imports the helper" in why and "pythonpath" in why
    settings = (repo / "pyproject.toml").read_text("utf-8")
    more = settings.replace('["src"]', '["src", "tests", "tests/far"]')
    (repo / "pyproject.toml").write_text(more, "utf-8")
    _git(repo, "commit", "-qam", "path")
    _git(repo, "branch", "-f", "now")
    _change(repo, "tests/far/tools.py")
    assert "tests/sub/test_far" in _selected_from(repo, "now")


def test_a_helper_in_a_folder_without_init_is_not_lost_in_silence(repo: Path) -> None:
    (repo / "tests/tools").mkdir()
    (repo / "tests/tools/money.py").write_text("x = 1\n", "utf-8")
    (repo / "tests/sub/test_far.py").write_text("from tools import money\n", "utf-8")
    (repo / "tests/test_near.py").write_text("import tests.tools.money\n", "utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "helper")
    _git(repo, "branch", "-f", "now")
    _change(repo, "tests/tools/money.py")
    why = choose(repo, "now")[0].everything
    assert why and "test_far.py imports the helper tools.money" in why


def test_a_deleted_test_that_another_one_imports_runs_everything(repo: Path) -> None:
    (repo / "tests/test_user.py").write_text("from test_price import test_p\n", "utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "user")
    _git(repo, "branch", "-f", "now")
    (repo / "tests/test_price.py").unlink()
    why = choose(repo, "now")[0].everything
    assert why and "test_user.py imports the helper test_price" in why


@pytest.mark.parametrize("line", ["from .test_price import test_p", "from . import test_price"])
def test_a_deleted_test_that_is_imported_from_the_same_package(repo: Path, line: str) -> None:
    (repo / "tests/__init__.py").write_text("", "utf-8")
    (repo / "tests/test_user.py").write_text(f"{line}\n", "utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "user")
    _git(repo, "branch", "-f", "now")
    (repo / "tests/test_price.py").unlink()
    why = choose(repo, "now")[0].everything
    assert why and "test_user.py imports the helper .test_price" in why


def test_the_sources_of_a_sample_project_are_not_ours(repo: Path) -> None:
    for name in ("tests/sample/src/shop.py", "packages/ink/src/ink.py"):
        (repo / name).parent.mkdir(parents=True)
        (repo / name).write_text("", "utf-8")
    _git(repo, "add", "-A")
    found = [p.relative_to(repo).as_posix() for p in load(repo).source_folders()]
    assert found == ["packages/ink/src", "src"]


def test_a_module_of_python_is_no_lost_helper(repo: Path) -> None:
    (repo / "tests/far").mkdir()
    (repo / "tests/far/json.py").write_text("", "utf-8")
    (repo / "tests/test_json.py").write_text("import json\n", "utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "json")
    _git(repo, "branch", "-f", "now")
    _change(repo, "src/shop/price.py")
    assert "price" in _selected_from(repo, "now")


def test_signs_alone_are_no_pattern_for_a_file(repo: Path) -> None:
    (repo / "src/shop/marks.py").write_text("SIGNS = ('*', '-*')\n", "utf-8")
    (repo / "tests/test_marks.py").write_text("import shop.marks\n", "utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "marks")
    _git(repo, "branch", "-f", "now")
    _change(repo, "README.md")
    assert "marks" not in _selected_from(repo, "now")


def test_slow_cases_run_only_for_the_files_that_they_prove(repo: Path) -> None:
    more = """
[tool.saf-affected.only]
"tests/test_scan.py" = ["src/shop/tax.py"]
"""
    settings = (repo / "pyproject.toml").read_text("utf-8")
    (repo / "pyproject.toml").write_text(settings + more, "utf-8")
    _git(repo, "commit", "-qam", "only")
    _git(repo, "branch", "-f", "now")
    _change(repo, "src/shop/price.py")
    assert "scan" not in _selected_from(repo, "now")
    _change(repo, "src/shop/tax.py")
    assert "scan" in _selected_from(repo, "now")
    _git(repo, "checkout", "--", ".")
    _change(repo, "tests/test_scan.py")
    assert "scan" in _selected_from(repo, "now")


def test_a_slow_test_stays_when_nothing_else_tests_the_file(repo: Path) -> None:
    more = '\n[tool.saf-affected.only]\n"tests/test_case.py" = ["lint.py"]\n"tests/none.py" = []\n'
    settings = (repo / "pyproject.toml").read_text("utf-8")
    (repo / "pyproject.toml").write_text(settings + more, "utf-8")
    _git(repo, "commit", "-qam", "only")
    _git(repo, "branch", "-f", "now")
    _change(repo, "tests/data/case.json")
    selection, _ = choose(repo, "now")
    assert "tests/test_case.py" in selection.tests
    assert "'only' names tests/none.py, but there is no such test file" in selection.notes


def test_a_broken_file_runs_everything(repo: Path) -> None:
    (repo / "src/shop/price.py").write_text("def (", "utf-8")
    selection, _ = choose(repo, "main")
    assert selection.everything and "cannot be read" in selection.everything


def test_without_a_change_nothing_runs(repo: Path) -> None:
    assert choose(repo, "main")[0].tests == {}


def test_commits_of_the_branch_count_and_later_ones_of_the_base_do_not(repo: Path) -> None:
    _git(repo, "switch", "-qc", "work")
    _change(repo, "src/shop/price.py")
    _git(repo, "commit", "-qam", "work")
    _git(repo, "switch", "-q", "main")
    _change(repo, "src/shop/tax.py")
    _git(repo, "commit", "-qam", "other")
    _git(repo, "switch", "-q", "work")
    assert _selected(repo) == {"boundary", "price", "walk", "scan"}


@pytest.fixture
def plugin(repo: Path) -> Path:
    settings = """
[project]
name = "plugin"
[project.entry-points."shop.plugins"]
ink = "ink:Plugin"
[tool.uv.sources]
shop = { path = "../shop" }
"""
    files = {
        "pyproject.toml": settings,
        "src/ink/__init__.py": "class Plugin: ...\n",
        "tests/test_ink.py": "import ink\n",
        "tests/test_loaded.py": "from shop.loader import GROUP\n",
        "tests/test_price.py": "from shop import price\n",
    }
    return _repo(repo.parent / "plugin", files)


def test_a_change_of_another_repository(repo: Path, plugin: Path) -> None:
    _change(repo, "src/shop/price.py", "tests/helper.py", ".github/x.yml", "src/shop/unused.py")
    selection, _ = choose(plugin, "main", repo)
    assert list(selection.tests) == ["tests/test_price.py"]
    assert "nothing here reaches src/shop/unused.py" in selection.notes
    _change(repo, "src/shop/contract.py")
    assert choose(plugin, "main", repo)[0].everything


def test_a_plugin_is_reached_through_the_loader_of_the_other_repository(plugin: Path) -> None:
    _change(plugin, "src/ink/__init__.py")
    assert set(choose(plugin, "main")[0].tests) == {"tests/test_ink.py", "tests/test_loaded.py"}


def test_a_missing_checkout_runs_everything(plugin: Path) -> None:
    (plugin.parent / "shop").rename(plugin.parent / "gone")
    _change(plugin, "src/ink/__init__.py")
    selection, _ = choose(plugin, "main")
    assert selection.everything and "missing" in selection.everything


def test_tests_of_another_checkout_are_no_evidence(
    repo: Path, plugin: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    copy = repo.parent / "copy"
    _git(repo, "clone", "-q", str(repo), str(copy))
    _change(copy, "src/shop/price.py")
    arguments = ["--repo", str(plugin), "--changed-repo", str(copy), "--base", "main"]
    assert main(arguments) == 0
    assert main([*arguments, "--run"]) == 2
    assert "not run" in capsys.readouterr().err


def test_an_unknown_base_is_an_error(repo: Path) -> None:
    assert main(["--repo", str(repo), "--base", "nowhere"]) == 2


@pytest.mark.parametrize(("line", "code"), [("assert True", 0), ("assert 'red' == 'blue'", 1)])
def test_run_returns_the_result(
    repo: Path, capsys: pytest.CaptureFixture[str], line: str, code: int
) -> None:
    for name in ("one", "two", "three"):
        body = line if name == "two" else "pass"
        (repo / f"tests/test_{name}.py").write_text(f"def test_{name}():\n    {body}\n", "utf-8")
    assert main(["--repo", str(repo), "--base", "main", "--run", "--parts", "2"]) == code
    output = capsys.readouterr().out
    assert "3 changed files; 5 of 22 test files" in output
    assert output.count("part ") == 2 and ("red" in output) == bool(code)


def test_a_test_file_that_cannot_be_imported_fails_the_run(repo: Path) -> None:
    (repo / "tests/test_new.py").write_text("import no_such_module\n", "utf-8")
    assert main(["--repo", str(repo), "--base", "main", "--run"]) == 1


def test_every_test_is_in_exactly_one_part(repo: Path) -> None:
    tests = [f"tests/{path.name}" for path in (repo / "tests").glob("test_*.py")]
    parts = split(expected(repo, tests), 5)
    assert sorted(t for part in parts for t in part) == sorted(tests)
    assert len(parts) == 5 and all(parts)


def test_a_deleted_text_selects_everything(repo: Path) -> None:
    _git(repo, "rm", "-q", "docs/rules/one.md")
    why = choose(repo, "main")[0].everything
    assert why == "docs/rules/one.md is deleted or renamed"


def test_a_list_left_over_in_the_shell_does_not_shorten_a_full_run(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAF_AFFECTED_MODULES", "shop.old")
    body = "import os\n\ndef test_e():\n    assert 'SAF_AFFECTED_MODULES' not in os.environ\n"
    (repo / "tests/test_env.py").write_text(body, "utf-8")
    assert run(repo, ["tests/test_env.py"], 1) == 0


def test_the_code_of_this_checkout_is_tested(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worktree borrows an environment in which another checkout is installed."""
    other = shutil.copytree(repo, tmp_path / "other")
    (repo / "src/shop/price.py").write_text("def price():\n    return 99\n", "utf-8")
    monkeypatch.setenv("PYTHONPATH", str(other / "src"))
    assert run(repo, ["tests/test_price.py"], 1) == 1


def test_the_longest_files_come_first() -> None:
    times = {"a": 1.0, "b": 9.0, "c": 2.0, "d": 3.0, "e": 3.0}
    assert split(times, 2) == [["b"], ["d", "e", "c", "a"]]


def test_the_time_of_a_file_is_kept_for_the_next_run(repo: Path) -> None:
    (repo / "tests/test_slow.py").write_text(
        "import time\n\nclass TestIt:\n    def test_s(self):\n        time.sleep(0.3)\n", "utf-8"
    )
    assert main(["--repo", str(repo), "--base", "main", "--run"]) == 0
    known = load_times(repo)
    assert known["tests/test_slow.py"] >= 0.3 and "tests/test_boundary.py" in known
    save_times(repo, {"tests/test_price.py": 60.0})
    times = expected(repo, ["tests/test_price.py", "tests/test_slow.py", "tests/test_stock.py"])
    assert times["tests/test_price.py"] == 60 and times["tests/test_stock.py"] > 0
    assert load_times(repo)["tests/test_slow.py"] == known["tests/test_slow.py"]


def test_a_test_can_ask_for_the_affected_modules(repo: Path) -> None:
    body = "import growth\nNAME = 'SAF_AFFECTED_MODULES'\n"
    (repo / "tests/growth.py").write_text("", "utf-8")
    (repo / "tests/test_growth.py").write_text(body, "utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "growth")
    _git(repo, "branch", "-f", "now")
    _change(repo, "src/shop/tax.py", "tests/test_growth.py")
    assert choose(repo, "now")[0].modules is None
    _git(repo, "checkout", "--", "tests/test_growth.py")
    modules = choose(repo, "now")[0].modules
    assert modules is not None and {"shop.tax", "shop.stock", "shop.server"} <= modules
    assert "shop.price" not in modules
    _change(repo, "tests/growth.py")
    assert choose(repo, "now")[0].modules is None


@pytest.mark.parametrize("name", ["replies/content_rules.py", "guardrails/pii_strip.py"])
def test_the_growth_tests_of_this_repository_belong_to_every_rule_module(name: str) -> None:
    """They found five slow patterns that the tests chosen by hand had missed."""
    project = load(ROOT)
    changed = f"packages/core/src/saf_core/{name}"
    selection = Selector(project, Graph([project])).select([Change(changed)])
    needed = {"packages/core/tests/test_issue58_growth.py", *project.always}
    needed |= {"packages/core/tests/test_h07_growth.py"} if "replies" in name else set()
    assert needed <= selection.tests.keys()
    assert selection.modules and f"saf_core.{name[:-3].replace('/', '.')}" in selection.modules


def test_the_command_starts() -> None:
    command = [sys.executable, "-m", "saf_testkit.affected", "--help"]
    done = subprocess.run(command, capture_output=True, text=True)  # noqa: S603
    assert "--changed-repo" in done.stdout


def test_the_lists_of_this_repository_name_existing_files() -> None:
    own = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["tool"]["saf-affected"]
    only = [name for test, files in own["only"].items() for name in (test, *files)]
    for pattern in (*own["always"], *own["everything"], *only):
        assert list(ROOT.glob(pattern)), pattern
