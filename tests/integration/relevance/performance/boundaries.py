"""Content-free logical context accounting, independent of physical connections.

Context return/exception is deliberately not classified as commit/rollback.
The caller supplies fixed diagnostic names and chooses the actual production
context methods to observe. No arguments, results, exception messages or SQL
are inspected. An open context remains visible across measurement windows.
"""

import re
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from threading import RLock
from time import monotonic_ns
from unittest.mock import patch


class BoundaryMeter:
    def __init__(self, root: Path, window: Callable[[], str | None]):
        self._root = root.resolve()
        self._window = window
        self._lock = RLock()
        self._stack = ContextVar("performance_boundaries", default=())
        self._records = []
        self._markers = []
        self._errors = 0

    @staticmethod
    def _name(value):
        if value is not None and (
            type(value) is not str or re.fullmatch(r"[a-zA-Z0-9_.-]{1,96}", value) is None
        ):
            raise ValueError("Diagnostic names must be fixed content-free labels.")
        return value

    def _caller(self):
        frame = sys._getframe(2)
        result = []
        while frame is not None:
            try:
                path = Path(frame.f_code.co_filename).relative_to(self._root)
            except ValueError:
                path = None
            if path is not None and path.parts and path.parts[0] == "branespace":
                result.append(f"{path.as_posix()}:{frame.f_code.co_name}")
            frame = frame.f_back
        return result

    def _enter(self, kind):
        try:
            with self._lock:
                record = {
                    "id": len(self._records) + 1,
                    "parent": self._stack.get()[-1] if self._stack.get() else None,
                    "kind": kind,
                    "window_entered": self._name(self._window()),
                    "window_exited": None,
                    "caller": self._caller(),
                    "outcome": "open",
                    "exception_type": None,
                    "elapsed_ns_instrumented": None,
                }
                self._records.append(record)
                return record, monotonic_ns()
        except Exception:
            self._errors += 1
            return None

    def _exit(self, entry, exception):
        if entry is None:
            return
        try:
            record, started = entry
            with self._lock:
                record.update(
                    window_exited=self._name(self._window()),
                    outcome="context_returned" if exception is None else "context_raised",
                    exception_type=None if exception is None else type(exception).__name__,
                    elapsed_ns_instrumented=monotonic_ns() - started,
                )
        except Exception:
            self._errors += 1

    @contextmanager
    def observe(self, owner, method: str, *, kind: str) -> Iterator[None]:
        """Observe one context method without changing its arguments or value."""
        self._name(kind)
        original = getattr(owner, method)

        @wraps(original)
        @contextmanager
        def measured(*args, **kwargs):
            entry = self._enter(kind)
            token = self._stack.set(
                self._stack.get() + (() if entry is None else (entry[0]["id"],))
            )
            error = None
            try:
                with original(*args, **kwargs) as value:
                    yield value
            except BaseException as exc:
                error = exc
                raise
            finally:
                self._exit(entry, error)
                self._stack.reset(token)

        with patch.object(owner, method, measured):
            yield

    def mark(self, name: str):
        """Record which observed contexts remain open at an effect boundary."""
        self._name(name)
        try:
            with self._lock:
                self._markers.append(
                    {
                        "name": name,
                        "window": self._name(self._window()),
                        "active_context_ids": [
                            item["id"] for item in self._records if item["outcome"] == "open"
                        ],
                    }
                )
        except Exception:
            self._errors += 1

    def report(self):
        with self._lock:
            if self._errors:
                raise RuntimeError("Boundary observations failed; measurement is invalid.")
            return {
                "contexts": [dict(item, caller=list(item["caller"])) for item in self._records],
                "markers": [
                    dict(item, active_context_ids=list(item["active_context_ids"]))
                    for item in self._markers
                ],
            }
