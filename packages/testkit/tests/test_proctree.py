"""The CLI does not outlive a hard-killed harness (Linux: PR_SET_PDEATHSIG)."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time

import pytest
from saf_testkit import proctree

#: The "harness": starts a long-running child the way the driver starts the CLI, prints its pid.
HARNESS = textwrap.dedent(
    """
    import subprocess, sys, time
    from saf_testkit.proctree import die_with_parent
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        start_new_session=True,
        preexec_fn=die_with_parent(),
    )
    print(child.pid, flush=True)
    time.sleep(120)
    """
)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    with open(f"/proc/{pid}/stat", encoding="ascii") as stat:  # a zombie is gone too
        return stat.read().split()[2] != "Z"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG is Linux-only")
def test_h05_tc_20_the_cli_dies_with_a_hard_killed_harness() -> None:
    harness = subprocess.Popen(  # noqa: S603 - fixed command
        [sys.executable, "-c", HARNESS], stdout=subprocess.PIPE, text=True
    )
    assert harness.stdout is not None
    child = int(harness.stdout.readline())
    assert _alive(child)
    harness.kill()  # SIGKILL: no clean-up code runs in the harness
    harness.wait()
    deadline = time.monotonic() + 10
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _alive(child)


def test_h05_tc_20_parent_death_signal_only_where_the_os_has_it() -> None:
    hook = proctree.die_with_parent()
    assert (hook is not None) == sys.platform.startswith("linux")
