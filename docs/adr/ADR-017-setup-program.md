# ADR-017 — One setup program for every helpdesk

- **Status:** Accepted
- **Date:** 2026-12-31
- **Decide again:** when a second connector uses it, or when Claude Code changes how a folder names its MCP servers.

## Context

Until now a person had to install packages, write two YAML files, set a key as an environment variable and register the MCP
server. Each step could fail with a message that only a developer understands.

## Decisions

1. **One package, `saf-setup`, asks and writes; the connector only answers.** A connector offers a class under the entry
   point `saf.setups` (`saf_adapter_sdk/setup.py`): how to get access, what is wrong, how to repair it, which tickets exist.
   The setup package knows no helpdesk, and the class never writes to the helpdesk.
2. **A finding has a code, a text for the person and an advice.** The log holds the code, never the text, an address, a key
   or the subject of a ticket. An unexpected error is logged with its kind and the line of code, without its message.
3. **Only safe repairs are automatic:** a missing file that the program wrote itself, a changed folder for Claude, another
   path of the same server. A settings file that a person broke is not overwritten. A new address or key is asked for.
   After five repairs the program stops.
4. **The key lies in the password store of the computer.** Without one, for example on a server, it lies in a file that only
   this user can read, and the setup says so. Only the server process gets it, never the configuration of Claude.
5. **One folder for Claude, instead of an entry in the person's own settings.** The same folder works in a terminal and in
   an IDE. It takes away the tools for commands, files and the internet. The start from the terminal also leaves out the
   person's other MCP servers; in an IDE they stay available, because no setting of a folder can switch them off.
6. **Only chosen tickets can be opened.** The setup asks for test tickets and writes them as a fixed list.
7. **`undo` removes only what the setup made.** It deletes the key and the setup's own folders (settings,
   workspace, data, log) completely and says so before. Other files next to them stay.
8. **Claude can guide the setup, but the person decides and types.** The setup asks first. The guide has three tools
   (`saf_setup/guide.py`) and sees states and codes. The access is typed into a window of the program, because everything that
   is typed into a chat goes to the provider of the model. Without Claude Code the same steps run as questions, so nobody
   needs the model to install or to repair.

## Not chosen

- An entry in the person's own Claude settings: it would be active in every project.
- An environment variable for the key: other programs and logs show it easily.
- Claude that runs the setup with its own commands: it would need a shell, and could read the key.
- A window as an installer: it would need its own signing and tests on every system.
