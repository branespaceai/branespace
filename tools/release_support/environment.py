"""Exact dev-lock Python environment custody for qualified release commands."""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.python_environment import (
    LockedWheelhouseSnapshot,
    inspect_locked_wheelhouse,
)
from tools.release_gate_runner.execution import (
    authenticate_python,
    private_gate_home,
    sanitized_environment,
)
from tools.release_support.identity import (
    DEV_LOCK,
    DEV_LOCK_SHA256,
    DEV_LOCKED_VERSIONS,
    QUALIFIED_PYTHON,
    ReleaseValidationError,
)


@dataclass(frozen=True, slots=True)
class QualifiedDevEnvironment:
    """A private child environment bound to the current dev-lock Python."""

    python: Path
    environment: Mapping[str, str] = field(repr=False)
    dependency_wheelhouse: Path
    dependency_lock_bytes: bytes = field(repr=False)
    wheelhouse_snapshot: LockedWheelhouseSnapshot = field(repr=False)

    def require_current(self) -> None:
        """Revalidate the lock, wheelhouse, venv metadata, and installed bytes."""

        if _dependency_lock_bytes() != self.dependency_lock_bytes:
            raise ReleaseValidationError("development dependency lock changed")
        found = authenticate_python(
            self.python,
            lock={"qualified_host": _qualified_host()},
            environment=self.environment,
            require_current_runtime=True,
            expected_distributions=DEV_LOCKED_VERSIONS,
            dependency_wheelhouse=self.dependency_wheelhouse,
            dependency_lock_bytes=self.dependency_lock_bytes,
            locked_wheelhouse=self.wheelhouse_snapshot,
        )
        if found != self.python:
            raise ReleaseValidationError("qualified release Python changed")


@contextmanager
def qualified_dev_environment(
    dependency_wheelhouse: Path,
) -> Iterator[QualifiedDevEnvironment]:
    """Hold a private environment and exact wheel closure across one command."""

    if not dependency_wheelhouse.is_absolute():
        raise ReleaseValidationError("dependency wheelhouse must be absolute")
    lock_bytes = _dependency_lock_bytes()
    wheelhouse_snapshot = inspect_locked_wheelhouse(
        dependency_wheelhouse,
        lock_bytes,
        include_bundled_pip=True,
    )
    with private_gate_home() as home:
        qualified = QualifiedDevEnvironment(
            python=Path(sys.executable).expanduser().absolute(),
            environment=sanitized_environment(home),
            dependency_wheelhouse=dependency_wheelhouse,
            dependency_lock_bytes=lock_bytes,
            wheelhouse_snapshot=wheelhouse_snapshot,
        )
        qualified.require_current()
        try:
            yield qualified
        except BaseException as primary:
            try:
                qualified.require_current()
            except ReleaseValidationError as currentness_error:
                primary.add_note(f"release environment also changed: {currentness_error}")
            raise
        else:
            qualified.require_current()


def _dependency_lock_bytes() -> bytes:
    contents = read_regular_input(DEV_LOCK, label="development dependency lock")
    if hashlib.sha256(contents).hexdigest() != DEV_LOCK_SHA256:
        raise ReleaseValidationError("development dependency lock differs from immutable R")
    return contents


def _qualified_host() -> Mapping[str, object]:
    return {
        "python_implementation": "CPython",
        "python_version": ".".join(map(str, QUALIFIED_PYTHON)),
        "pip_version": "26.1.1",
    }


__all__ = ["QualifiedDevEnvironment", "qualified_dev_environment"]
