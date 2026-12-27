"""What the judge of the guided demo gets of earlier scenes."""

from __future__ import annotations

from typing import Any

from saf_testkit.guided.unattended import OUTLINE, _newest


def _scene(n: int) -> dict[str, Any]:
    wrote = {"tool": "write_note", "input": {}, "result": f'{{"status": "QUEUED"}}{"x" * 2000}'}
    return {"n": n, "conversation": [{"assistant": "handed over", "tools_used": [wrote]}]}


def test_older_scenes_keep_the_status_of_what_was_written() -> None:
    """Without it the judge could not see that a ticket had been handed over (live run)."""
    scenes = [_scene(n) for n in range(5)]
    assert _newest(scenes) == scenes
    found = _newest(scenes, most=5000)
    assert [scene["n"] for scene in found] == [0, 1, 2, 3, 4]
    assert found[3:] == scenes[3:]
    old = found[0]["conversation"][0]["tools_used"][0]["result"]
    assert "QUEUED" in old and "[cut here for the judge]" in old and len(old) < OUTLINE + 40
