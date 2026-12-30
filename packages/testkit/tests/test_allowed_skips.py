"""A skip that nobody allowed makes the run red. Real pytest runs in an empty folder."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from saf_testkit.allowed_skips import Allowed, read_allowed

ALLOWED = '[[skip]]\nreason = "needs a printer"\nwhy = "no printer here"\n'
PASSES = "def test_a():\n    pass\n"
SKIPS = "import pytest\n@pytest.mark.skip(reason={!r})\ndef test_s():\n    pass\n"


def run(folder: Path, files: dict[str, str], *, allowed: str | None = ALLOWED) -> tuple[int, str]:
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    options = ["-p", "saf_testkit.allowed_skips"]
    if allowed is not None:
        (folder / "allowed.toml").write_text(allowed, encoding="utf-8")
        options += ["--allowed-skips", "allowed.toml"]
    command = [sys.executable, "-m", "pytest", "-q", "-rs", "-c", "none.ini", *options]
    (folder / "none.ini").write_text("[pytest]\n", encoding="utf-8")
    done = subprocess.run(  # noqa: S603 - our own pytest
        command, cwd=folder, capture_output=True, text=True, check=False
    )
    return done.returncode, done.stdout + done.stderr


def test_an_allowed_skip_is_green(tmp_path: Path) -> None:
    code, _ = run(tmp_path, {"test_a.py": PASSES + SKIPS.format("this needs a printer")})
    assert code == 0


@pytest.mark.parametrize(
    "text",
    [
        SKIPS.format("the core is too old"),
        "import pytest\npytest.importorskip('saf_gone')\n",
        "import pytest\ndef test_s():\n    pytest.skip('later')\n",
    ],
)
def test_any_other_skip_is_red_and_named(tmp_path: Path, text: str) -> None:
    code, out = run(tmp_path, {"test_a.py": PASSES, "test_b.py": text})
    assert code == 1
    assert "skipped without permission" in out and "test_b.py" in out.split("permission")[1]


def test_a_run_that_ends_early_is_red(tmp_path: Path) -> None:
    text = "import pytest\ndef test_e():\n    pytest.exit('x', returncode=0)\n" + PASSES
    code, out = run(tmp_path, {"test_a.py": text})
    assert code == 1 and "2 test(s) did not finish" in out


def test_without_the_option_nothing_changes(tmp_path: Path) -> None:
    assert run(tmp_path, {"test_a.py": PASSES + SKIPS.format("later")}, allowed=None)[0] == 0


def test_an_expected_failure_is_no_skip(tmp_path: Path) -> None:
    text = PASSES + "import pytest\n@pytest.mark.xfail\ndef test_x():\n    1 / 0\n"
    assert run(tmp_path, {"test_a.py": text})[0] == 0


def test_a_failed_test_keeps_its_own_result(tmp_path: Path) -> None:
    text = "def test_f():\n    assert False\n" + SKIPS.format("later")
    code, out = run(tmp_path, {"test_a.py": text})
    assert code == 1 and "1 failed" in out


def test_an_entry_can_be_limited_to_a_system() -> None:
    entry = Allowed("is Linux-only", ("win32",))
    assert entry.covers("PR_SET_PDEATHSIG is Linux-only", "win32")
    assert not entry.covers("PR_SET_PDEATHSIG is Linux-only", "linux")


@pytest.mark.parametrize(
    "text",
    [
        '[[skip]]\nreason = "x"\n',
        '[[skip]]\nreason = ""\nwhy = "y"\n',
        '[[skip]]\nreason = "x"\nwhy = "y"\nonly = ["win32"]\n',
        '[[skip]]\nreason = "x"\nwhy = "y"\non = []\n',
        '[[skip]]\nreason = "x"\nwhy = "y"\non = "win32"\n',
        '[skips]\nreason = "x"\n',
        "[[skip",
    ],
)
def test_a_wrong_file_is_an_error(tmp_path: Path, text: str) -> None:
    file = tmp_path / "allowed.toml"
    file.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        read_allowed(file)
    assert run(tmp_path, {"test_a.py": PASSES}, allowed=text)[0] == pytest.ExitCode.USAGE_ERROR


def test_a_missing_file_is_an_error(tmp_path: Path) -> None:
    options = ["-p", "saf_testkit.allowed_skips", "--allowed-skips", "gone.toml"]
    done = subprocess.run(  # noqa: S603 - our own pytest
        [sys.executable, "-m", "pytest", *options], cwd=tmp_path, check=False
    )
    assert done.returncode == pytest.ExitCode.USAGE_ERROR
