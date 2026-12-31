"""Keys of the helpdesk: in the password store of the operating system.

Another program of the same user can read that store, too. It keeps the key out of files, terminals
and the settings of Claude, but it is no protection against a model that may run commands.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

import keyring
from keyring.errors import NoKeyringError

SERVICE = "support-agent"
# REFUSED: each store has its own errors; the one of Windows belongs to no common kind. None of
# them is shown or logged, because its text could hold a name or a value.


class KeyStore:
    """``file`` is used only where the computer has no password store, such as a server."""

    def __init__(self, name: str, file: Path) -> None:
        # Two installations on one computer never share a key: the folder is part of the name.
        place = hashlib.sha256(os.path.normcase(file.resolve()).encode()).hexdigest()[:12]
        self._name = f"{name}-{place}"
        self._file = file
        #: After ``delete``: the key was in the file, but the locked store may hold an older one.
        self.may_be_in_store = False

    @property
    def is_file(self) -> bool:
        return self._file.is_file()

    def save(self, keys: Mapping[str, str]) -> None:
        try:
            for variable, key in keys.items():
                keyring.set_password(SERVICE, f"{self._name}/{variable}", key)
        except Exception:  # noqa: BLE001 - see REFUSED
            # Not even the kind of the error is of use here: there is no store.
            self._save_in_file(keys)
        else:
            self._file.unlink(missing_ok=True)

    def _save_in_file(self, keys: Mapping[str, str]) -> None:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        self._file.unlink(missing_ok=True)
        # Made with the final rights: at no time may another user read it.
        handle = os.open(self._file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(dict(keys), file)

    def load(self, variables: Sequence[str]) -> dict[str, str]:
        """Only the keys that exist."""
        if self.is_file:
            stored = json.loads(self._file.read_text(encoding="utf-8"))
            return {name: stored[name] for name in variables if name in stored}
        found = {}
        for variable in variables:
            try:
                key = keyring.get_password(SERVICE, f"{self._name}/{variable}")
            except Exception:  # noqa: BLE001 - see REFUSED
                key = None
            if key:
                found[variable] = key
        return found

    def delete(self, variables: Sequence[str]) -> bool:
        """False: at least one key may still be there, for example because the store is locked."""
        is_gone = all([self._is_deleted(f"{self._name}/{variable}") for variable in variables])
        if not is_gone and not self.is_file:
            return False
        self._file.unlink(missing_ok=True)
        self.may_be_in_store = not is_gone
        return True

    @staticmethod
    def _is_deleted(entry: str) -> bool:
        try:
            keyring.delete_password(SERVICE, entry)
        except NoKeyringError:
            return True  # without a store nothing was ever kept in it
        except Exception:  # noqa: BLE001, S110 - see REFUSED
            pass  # it was never there, or the store refuses: the next line tells the two apart
        try:
            return keyring.get_password(SERVICE, entry) is None
        except Exception:  # noqa: BLE001 - see REFUSED
            return False
