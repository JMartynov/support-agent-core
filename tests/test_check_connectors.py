"""A connector counts as tested only against this working copy of the core."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import saf_adapter_sdk


def _load() -> Any:
    path = Path(__file__).resolve().parents[1] / "scripts" / "check_connectors.py"
    spec = importlib.util.spec_from_file_location("check_connectors", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cc = _load()


def git(repo: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *identity, *args], cwd=repo, check=True, capture_output=True)


def make_repo(path: Path) -> Path:
    path.mkdir()
    (path / "pyproject.toml").write_text("", encoding="utf-8")
    git(path, "init", "-q")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "first")
    return path


@pytest.fixture
def core(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "core")


@pytest.fixture
def connector(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "adapter-demo")


@pytest.fixture
def good_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cc, "check_origin", lambda connector, core: None)


def run(
    core: Path, *connectors: Path, result_text: str = "passed", dirty: bool = False
) -> tuple[int, list[str]]:
    tested: list[str] = []

    def test(connector: Path, args: Sequence[str]) -> str:
        tested.append(connector.name)
        return result_text

    result = cc.check(core, connectors, allow_dirty=dirty, pytest_args=[], test=test)
    return result, tested


@pytest.mark.usefixtures("good_origin")
def test_pass_and_fail_name_connector_and_core_commit(
    core: Path, connector: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    head = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=core, text=True)
    assert run(core, connector) == (0, ["adapter-demo"])
    assert "adapter-demo: passed" in capsys.readouterr().out
    assert run(core, connector, result_text="FAILED (pytest code 1)") == (1, ["adapter-demo"])
    out = capsys.readouterr().out
    assert "adapter-demo: FAILED (pytest code 1)" in out
    assert f"core: {head.strip()}" in out


def test_no_connector_is_a_failure(core: Path) -> None:
    assert cc.find_connectors(core) == []
    assert run(core) == (1, [])


def test_connectors_are_found_next_to_the_core(
    core: Path, connector: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cc.find_connectors(core) == [connector]
    broken = core.parent / "adapter-broken"
    broken.mkdir()
    assert cc.find_connectors(core) == [broken, connector]
    assert run(core, broken) == (1, [])
    assert "adapter-broken: NOT TESTED: it has no pyproject.toml" in capsys.readouterr().out


def test_a_connector_is_found_by_what_it_registers(core: Path, connector: Path) -> None:
    def folder(name: str, text: str) -> Path:
        path = core.parent / name
        path.mkdir()
        (path / "pyproject.toml").write_text(text, encoding="utf-8")
        return path

    entry = '[project.entry-points."saf.adapters"]\ny = "y:create"\n'
    other = folder("saf-adapter-y", entry)
    broken = folder("saf-broken", entry + "[")
    folder("a-library", '[project]\nname = "a-library"\n')
    folder("a-source", '[project.entry-points."saf.sources"]\ny = "y:create"\n')
    (core / "pyproject.toml").write_text(entry, encoding="utf-8")
    (core.parent / "no-project").mkdir()
    assert cc.find_connectors(core) == [connector, other, broken]


@pytest.mark.usefixtures("good_origin")
def test_the_connectors_are_named_before_the_tests(
    core: Path, connector: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(core, connector) == (0, ["adapter-demo"])
    out = capsys.readouterr().out
    assert out.index("connectors: adapter-demo") < out.index("adapter-demo: passed")


@pytest.mark.usefixtures("good_origin")
def test_uncommitted_changes(
    core: Path, connector: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (connector / "new.py").write_text("", encoding="utf-8")
    assert run(core, connector) == (1, [])
    assert "NOT TESTED: it has uncommitted changes" in capsys.readouterr().out
    assert run(core, connector, dirty=True) == (0, ["adapter-demo"])
    assert "no evidence for a commit" in capsys.readouterr().out


@pytest.mark.usefixtures("good_origin")
def test_uncommitted_changes_of_the_core_are_said(
    core: Path, connector: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (core / "new.py").write_text("", encoding="utf-8")
    assert run(core, connector)[0] == 0
    assert "no evidence for a commit" in capsys.readouterr().out


def test_an_old_copy_is_said(core: Path) -> None:
    assert "OLD" not in cc.state(core, time.time())[0]
    assert "OLD: check its remote" in cc.state(core, time.time() + 9 * 86400)[0]


SITE = "/somewhere/site-packages/x/__init__.py"


@pytest.mark.parametrize(
    ("sdk", "other", "accepted"),
    [
        ("here", "here", True),
        ("here", "", True),  # a connector without the engine
        ("", "here", False),
        (SITE, "here", False),
        ("here", SITE, False),
        (None, None, False),  # no answer at all
    ],
)
def test_only_this_copy_of_the_core_is_accepted(
    core: Path,
    connector: Path,
    monkeypatch: pytest.MonkeyPatch,
    sdk: str | None,
    other: str | None,
    accepted: bool,
) -> None:
    here = str(core / "packages" / "x" / "__init__.py")
    rows = [("saf_adapter_sdk", sdk), ("saf_core", other)]
    answer = "".join(f"{n}\t{here if o == 'here' else o}\n" for n, o in rows if o is not None)
    real = cc._run

    def fake(command: Sequence[str], cwd: Path, *, show: bool = False) -> Any:
        return (0, answer) if command[0] == "uv" else real(command, cwd, show=show)

    monkeypatch.setattr(cc, "_run", fake)
    assert run(core, connector) == ((0, ["adapter-demo"]) if accepted else (1, []))


PASSES = "def test_ok():\n    pass\n"
SKIPS = "import pytest\n@pytest.mark.skip(reason={!r})\ndef test_s():\n    pass\n"


EXITS = "import pytest\ndef test_z():\n    pytest.exit('enough', returncode=0)\n"


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"test_a.py": PASSES}, "passed"),
        ({"test_a.py": "def test_no():\n    assert False\n"}, "FAILED (pytest code 1)"),
        ({}, "FAILED (pytest code 5)"),
        # Exit code 0 of pytest, but something was not tested:
        ({"test_a.py": PASSES + SKIPS.format("needs a newer core")}, "FAILED (1 test(s) or"),
        (
            {"test_a.py": PASSES, "test_b.py": "import pytest\npytest.importorskip('saf_gone')\n"},
            "FAILED (1 test(s) or",
        ),
        ({"test_a.py": PASSES + SKIPS.format("PR_X is Linux-only")}, "passed"),
        ({"test_a.py": SKIPS.format("PR_X is Linux-only")}, "FAILED (no test ran)"),
        # The run ends with exit code 0 before the failing test, and in the last test:
        (
            {"test_a.py": PASSES + EXITS, "test_b.py": "def test_no():\n    assert False\n"},
            "FAILED (2 test(s) did not finish",
        ),
        ({"test_a.py": PASSES + EXITS}, "FAILED (1 test(s) did not finish"),
        (
            {"test_a.py": PASSES + "import pytest\n@pytest.mark.xfail\ndef test_x():\n    1 / 0\n"},
            "passed",
        ),
    ],
)
def test_the_real_test_run(
    connector: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], expected: str
) -> None:
    assert cc.PYTHON == ("uv", "run", "--frozen", "python")
    monkeypatch.setattr(cc, "PYTHON", (sys.executable,))
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k nothing")  # must not reach the connector
    for name, text in files.items():
        (connector / name).write_text(text, encoding="utf-8")
    assert cc.run_tests(connector, ["-p", "no:cacheprovider"]).startswith(expected)


def test_the_question_for_the_origin_gives_real_paths(tmp_path: Path) -> None:
    out = cc._run([sys.executable, "-c", cc.ORIGIN_CODE], tmp_path)[1]
    answer = dict(line.split("\t") for line in out.splitlines())
    assert Path(answer["saf_adapter_sdk"]) == Path(saf_adapter_sdk.__file__)
    assert set(answer) == {"saf_adapter_sdk", "saf_core", "saf_storage_sqlite"}


def test_variables_that_change_the_test_are_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("VIRTUAL_ENV", "PYTHONPATH", "PYTEST_ADDOPTS", "GIT_DIR", "SAF_KEPT"):
        monkeypatch.setenv(name, "x")
    code = "import os; print(*sorted(os.environ))"
    names = cc._run([sys.executable, "-c", code], tmp_path)[1].split()
    assert "SAF_KEPT" in names
    assert not {"VIRTUAL_ENV", "PYTHONPATH", "PYTEST_ADDOPTS", "GIT_DIR"} & set(names)


def test_after_the_time_limit_no_process_is_left(tmp_path: Path) -> None:
    late = tmp_path / "late"
    child = f"import time, pathlib; time.sleep(8); pathlib.Path({str(late)!r}).touch()"
    parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
    start = time.monotonic()
    with pytest.raises(cc.Refused, match="did not finish in 2 seconds"):
        cc._run([sys.executable, "-c", parent], tmp_path, limit_sec=2)
    time.sleep(max(0, 12 - (time.monotonic() - start)))
    assert not late.exists()


@pytest.mark.usefixtures("good_origin")
def test_connectors_that_were_left_out_are_said(
    core: Path, connector: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make_repo(core.parent / "adapter-other")
    monkeypatch.setattr(cc, "REPO", core)
    monkeypatch.setattr(cc, "PYTHON", (sys.executable,))
    (connector / "test_a.py").write_text(PASSES, encoding="utf-8")
    git(connector, "add", ".")
    git(connector, "commit", "-q", "-m", "test")
    assert cc.main(["--only", "adapter-demo"]) == 0
    assert "Not tested, because of --only: adapter-other" in capsys.readouterr().out
    assert cc.main([]) == 1  # the other one has no test


@pytest.mark.usefixtures("good_origin")
def test_a_suite_that_was_stopped_is_not_tested(
    core: Path, connector: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cc, "REPO", core)
    monkeypatch.setattr(cc, "PYTHON", (sys.executable,))
    slow = PASSES + "def test_slow():\n    import time\n    time.sleep(60)\n"
    (connector / "test_a.py").write_text(slow, encoding="utf-8")
    git(connector, "add", ".")
    git(connector, "commit", "-q", "-m", "test")
    assert cc.main(["--minutes", "0.1"]) == 1
    out = capsys.readouterr().out
    assert "adapter-demo: NOT TESTED: " in out and "did not finish in 6 seconds" in out
    assert "--minutes" in out


@pytest.mark.usefixtures("good_origin", "connector")
@pytest.mark.parametrize(("args", "seconds"), [([], 5400), (["--minutes", "120"], 7200)])
def test_the_limit_reaches_the_tests(
    core: Path, monkeypatch: pytest.MonkeyPatch, args: list[str], seconds: float
) -> None:
    limits = []

    def tests(connector: Path, pytest_args: Sequence[str], limit_sec: float) -> str:
        limits.append(limit_sec)
        return "passed"

    monkeypatch.setattr(cc, "REPO", core)
    monkeypatch.setattr(cc, "run_tests", tests)
    assert cc.main(args) == 0 and limits == [seconds]


@pytest.mark.parametrize("wrong", ["0", "-5", "nan", "inf", "x"])
def test_a_limit_that_is_none_is_refused(wrong: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cc.main([f"--minutes={wrong}"])
    assert stopped.value.code == 2
    assert "more than 0 and at most 1440 minutes" in capsys.readouterr().err


def test_a_program_that_cannot_be_stopped_is_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = cc._stop_tree
    monkeypatch.setattr(cc, "_stop_tree", lambda child: real(child) and False)
    with pytest.raises(cc.Refused, match="in 1 seconds and could not be stopped"):
        cc._run([sys.executable, "-c", "import time; time.sleep(60)"], tmp_path, limit_sec=1)


def test_a_program_that_still_runs_is_no_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class Stubborn:
        pid = 0

        def wait(self, timeout: float) -> int:
            raise subprocess.TimeoutExpired("x", timeout)

    def stops_nothing(*_args: object, **_kwargs: object) -> None:
        """No real program is touched."""

    monkeypatch.setattr(cc.subprocess, "run", stops_nothing)
    monkeypatch.setattr(cc.os, "killpg", stops_nothing, raising=False)
    assert cc._stop_tree(Stubborn()) is False


def test_taskkill_is_started_by_its_full_path(monkeypatch: pytest.MonkeyPatch) -> None:
    class Ended:
        pid = 0

        def wait(self, timeout: float) -> int:
            return 0

    started: list[str] = []
    monkeypatch.setattr(cc.sys, "platform", "win32")
    monkeypatch.setattr(cc.subprocess, "run", lambda command, **_: started.append(command[0]))
    monkeypatch.setenv("SYSTEMROOT", r"D:\Windows")
    assert cc._stop_tree(Ended()) is True
    assert started == [r"D:\Windows\System32\taskkill.exe"]


def test_the_program_ends_with_the_code_of_a_failure(tmp_path: Path) -> None:
    script = make_repo(tmp_path / "core") / "scripts" / "check_connectors.py"
    script.parent.mkdir()
    shutil.copy(cc.__file__, script)
    done = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
    assert done.returncode == 1
    assert "FAILED: no connector" in done.stdout
