"""No server secret outlives its session, even after a hard kill of the harness."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

from saf_testkit import private_dir

FAKE_KEY = "FAKE_helpdesk_key_private_dir"  # noqa: S105 - synthetic

#: A "harness" that opens a session folder, writes a config with the key and waits to be killed.
HARNESS = textwrap.dedent(
    """
    import sys, time
    from pathlib import Path
    from saf_testkit import private_dir
    with private_dir.session_folder(Path(sys.argv[1])) as folder:
        (folder / "mcp-config.json").write_text(sys.argv[2])
        print(folder, flush=True)
        time.sleep(120)
    """
)


def _harness(root: Path) -> tuple[subprocess.Popen[str], Path]:
    proc = subprocess.Popen(  # noqa: S603 - fixed command
        [sys.executable, "-c", HARNESS, str(root), FAKE_KEY],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    return proc, Path(proc.stdout.readline().strip())


def test_h05_tc_23_a_hard_killed_harness_leaves_no_secret_for_the_next_session(
    tmp_path: Path,
) -> None:
    killed, dead_folder = _harness(tmp_path)
    alive, live_folder = _harness(tmp_path)
    try:
        killed.kill()  # SIGKILL / TerminateProcess: no clean-up code runs
        killed.wait()
        time.sleep(0.5)
        assert FAKE_KEY in (dead_folder / "mcp-config.json").read_text()  # left behind ...
        with private_dir.session_folder(tmp_path) as mine:  # ... until the next session starts
            assert not dead_folder.exists()
            assert live_folder.exists()  # another harness that still runs keeps its folder
            assert (mine / private_dir.OWNER).read_text() == str(os.getpid())
        assert not mine.exists()
    finally:
        alive.kill()
        alive.wait()


def test_h05_tc_23_folders_without_an_owner_are_removed_only_after_a_grace_time(
    tmp_path: Path,
) -> None:
    young = tmp_path / f"{private_dir.PREFIX}young"
    old = tmp_path / f"{private_dir.PREFIX}old"
    other = tmp_path / "unrelated"
    for folder in (young, old, other):
        folder.mkdir()
    past = time.time() - private_dir.GRACE_SEC - 5
    os.utime(old, (past, past))
    os.utime(other, (past, past))
    assert private_dir.remove_stale(tmp_path, lambda _pid: True) == [old]
    assert young.exists() and other.exists()


def test_h05_tc_23_pid_alive() -> None:
    assert private_dir.pid_alive(os.getpid())
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    assert not private_dir.pid_alive(proc.pid)
    assert not private_dir.pid_alive(0)
