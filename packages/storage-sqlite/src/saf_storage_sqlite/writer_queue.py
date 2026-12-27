"""Single-writer queue: all writes go through one connection on one thread (NFR-04-02)."""

from __future__ import annotations

import queue
import sqlite3
import threading
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any, TypeVar

from .engine import Database, Profile

T = TypeVar("T")
_STOP = object()


class WriterQueue:
    """Serialises write callables; each runs inside its own ``BEGIN IMMEDIATE`` transaction."""

    def __init__(self, db: Database, profile: Profile = "ledger") -> None:
        self._db = db
        self._profile: Profile = profile
        self._queue: queue.Queue[Any] = queue.Queue()
        self._closed = False
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="saf-writer", daemon=True)
        self._thread.start()

    def submit(self, fn: Callable[[sqlite3.Connection], T]) -> Future[T]:
        future: Future[T] = Future()
        with self._lock:
            if self._closed or not self._thread.is_alive():
                raise RuntimeError("WriterQueue is closed")
            self._queue.put((fn, future))
        return future

    def _fail_pending(self, exc: BaseException) -> None:
        with self._lock:
            self._closed = True
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                return
            if item is not _STOP and item[1].set_running_or_notify_cancel():
                item[1].set_exception(exc)

    def _run(self) -> None:
        try:
            conn = self._db.connect(self._profile)
        except BaseException as exc:  # noqa: BLE001 - surfaced through the futures
            self._fail_pending(exc)
            return
        try:
            while True:
                item = self._queue.get()
                if item is _STOP:
                    return
                fn, future = item
                if not future.set_running_or_notify_cancel():
                    continue
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    result = fn(conn)
                    conn.execute("COMMIT")
                except BaseException as exc:  # noqa: BLE001 - handed to the caller
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    future.set_exception(exc)
                else:
                    future.set_result(result)
        finally:
            conn.close()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._queue.put(_STOP)
        self._thread.join()
        self._fail_pending(RuntimeError("WriterQueue is closed"))

    def __enter__(self) -> WriterQueue:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
