"""Claude Code asks this program before each tool: only the support tools may run.

A list of forbidden tools is not enough, because a new version of Claude Code can bring a new tool,
for example one that sends a message. So this names what may run and refuses everything else. It
also counts in VS Code and JetBrains, and for the connectors that this person uses elsewhere.

It is started by its path, without the folder of Claude in the search path, and imports nothing of
this project, so that it answers at once.
"""

from __future__ import annotations

import json
import sys

#: They show the person a question or a list, or find a skill or a tool. They send nothing.
HARMLESS = ("Skill", "ToolSearch", "AskUserQuestion", "TodoWrite")
REFUSED = 2


def main() -> int:
    prefix = sys.argv[1] if len(sys.argv) == 2 else ""
    try:
        tool = json.loads(sys.stdin.buffer.read().decode("utf-8"))["tool_name"]
        is_good = prefix.startswith("mcp__") and (tool.startswith(prefix) or tool in HARMLESS)
    except Exception:  # noqa: BLE001 - whatever it is: what was not understood may not run
        is_good = False
    if is_good:
        return 0
    print("Not in this folder: only the tools of the support agent may be used.", file=sys.stderr)
    return REFUSED


if __name__ == "__main__":
    sys.exit(main())
