"""Private local-NTFS bootstrap directories, locks and bounded atomic records.

These are host bootstrap mechanisms, not a feature-plugin filesystem service.
They preserve the existing cooperative same-user startup/maintenance boundary.
"""

from __future__ import annotations

import re
import secrets
import time
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path, PureWindowsPath

from branespace.bootstrap.home.paths import EMPTY_HOME_REQUIRED
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .files import WindowsBootstrapApi

_ERROR = "Private Windows bootstrap custody is unavailable."
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])\Z", re.I)


class WindowsBootstrapBusyError(CoreStorageUnavailable):
    """A verified bootstrap lock is held by another operation."""


def _component(name: str) -> None:
    if (
        not name
        or name in {".", ".."}
        or len(name.encode("utf-16-le")) > 510
        or name.endswith((".", " "))
        or any(ord(char) < 32 or char in '/<>:"\\|?*' for char in name)
        or _RESERVED.fullmatch(name.split(".", 1)[0])
    ):
        raise CoreStorageUnavailable(_ERROR)


def _path_parts(path: Path) -> tuple[str, ...]:
    parsed = PureWindowsPath(str(path))
    if (
        not parsed.is_absolute()
        or not re.fullmatch(r"[A-Za-z]:", parsed.drive)
        or not 2 <= len(parsed.parts) <= 256
    ):
        raise CoreStorageUnavailable(_ERROR)
    for component in parsed.parts[1:]:
        _component(component)
    return ("\\??\\" + parsed.anchor, *parsed.parts[1:])


def _private(api, handle):
    facts = api.facts(handle)
    api.no_named_streams(handle, facts)
    if api.security.inspect(handle) != "mutable":
        raise CoreStorageUnavailable(_ERROR)
    return facts


def _new_directory(api, parent, name, *, exclusive=False):
    with api.security.descriptor("mutable") as descriptor:
        try:
            handle = api.open(parent, name, directory=True, create=True, descriptor=descriptor)
        except FileExistsError:
            if exclusive:
                raise
            handle = api.open(parent, name, directory=True, writable=True)
    try:
        _private(api, handle)
        api.flush(handle)
        api.flush(parent)
        return handle
    except BaseException:
        api.close(handle)
        raise


@contextmanager
def _absolute(api, path: Path, *, create: bool = False, new_leaf: bool = False):
    """Retain all no-reparse ancestors; deny their rename throughout custody."""
    parts = _path_parts(path)
    with ExitStack() as stack:
        parent = None
        current = None
        previous_name = None
        for index, name in enumerate(parts):
            is_leaf = index == len(parts) - 1
            if new_leaf and is_leaf:
                with api.opened(parent, previous_name, directory=True, writable=True) as writable:
                    if api.facts(writable).identity != api.facts(current).identity:
                        raise CoreStorageUnavailable(_ERROR) from None
                    child = _new_directory(api, writable, name, exclusive=True)
            else:
                try:
                    child = api.open(current, name, directory=True, writable=is_leaf)
                except FileNotFoundError:
                    if not create or current is None:
                        raise
                    # Reopen the exact parent with write rights before creation
                    # and flushing; existing ancestors need no mutation.
                    with api.opened(
                        parent, previous_name, directory=True, writable=True
                    ) as writable:
                        if api.facts(writable).identity != api.facts(current).identity:
                            raise CoreStorageUnavailable(_ERROR) from None
                        child = _new_directory(api, writable, name)
            stack.callback(api.close, child)
            parent, current, previous_name = current, child, name
            if index == 0:
                api.local_volume(current)
        api.local_volume(current)
        _private(api, current)
        yield current


def create_private_directory(path: Path) -> None:
    """Create one absent private leaf without adopting or creating its ancestors."""
    api = WindowsBootstrapApi()
    try:
        with _absolute(api, path, new_leaf=True):
            pass
    except FileExistsError:
        raise CoreStorageUnavailable("Backup requires a new archive directory.") from None
    except OSError as exc:
        raise CoreStorageUnavailable(_ERROR) from exc


def ensure_private_home(
    home: Path, directories: tuple[str, ...], *, require_empty: bool = False
) -> None:
    api = WindowsBootstrapApi()
    try:
        with _absolute(api, home, create=True) as root:
            if require_empty and next(api.names(root), None) is not None:
                raise CoreStorageUnavailable(EMPTY_HOME_REQUIRED)
            for relative in directories:
                with ExitStack() as stack:
                    current = root
                    for name in relative.split("/"):
                        _component(name)
                        try:
                            child = api.open(current, name, directory=True, writable=True)
                        except FileNotFoundError:
                            child = _new_directory(api, current, name)
                        stack.callback(api.close, child)
                        _private(api, child)
                        api.flush(child)
                        api.flush(current)
                        current = child
    except OSError as exc:
        raise CoreStorageUnavailable(_ERROR) from exc


class WindowsBootstrapDirectory:
    """Live private directory retained by one bootstrap operation, never a path token."""

    def __init__(self, api, handle):
        self.api, self.handle = api, handle
        self.active = True

    def require(self):
        if not self.active:
            raise CoreStorageUnavailable(_ERROR)
        return _private(self.api, self.handle)

    def flush(self):
        self.require()
        self.api.flush(self.handle)

    def names(self):
        self.require()
        for name in self.api.names(self.handle):
            _component(name)
            yield name
        self.require()

    def read(self, filename: str, max_bytes: int) -> bytes | None:
        self.require()
        _component(filename)
        try:
            handle = self.api.open(self.handle, filename, directory=False)
        except FileNotFoundError:
            return None
        with ExitStack() as stack:
            stack.callback(self.api.close, handle)
            before = _private(self.api, handle)
            if before.directory or not 0 < before.size <= max_bytes:
                raise CoreStorageUnavailable(_ERROR)
            contents = self.api.read(handle, max_bytes)
            if len(contents) != before.size or _private(self.api, handle) != before:
                raise CoreStorageUnavailable(_ERROR)
            with self.api.opened(self.handle, filename, directory=False) as named:
                if _private(self.api, named) != before:
                    raise CoreStorageUnavailable(_ERROR)
            return contents

    def remove(self, filename: str, max_bytes: int, *, expected: bytes | None = None) -> None:
        """Delete only the retained private file; a failed deletion is not retried."""
        self.require()
        _component(filename)
        try:
            handle = self.api.open(
                self.handle, filename, directory=False, removable=True, exclusive=True
            )
        except FileNotFoundError:
            if expected is not None:
                raise CoreStorageUnavailable(_ERROR) from None
            return
        with ExitStack() as stack:
            stack.callback(self.api.close, handle)
            facts = _private(self.api, handle)
            if facts.directory or not 0 < facts.size <= max_bytes:
                raise CoreStorageUnavailable(_ERROR)
            if expected is not None and self.api.read(handle, max_bytes) != expected:
                raise CoreStorageUnavailable(_ERROR)
            # Validation and disposition use this exact native handle while
            # write/delete sharing is denied.
            self.api.delete(handle)
        self.flush()
        if self.read(filename, max_bytes) is not None:
            raise CoreStorageUnavailable(_ERROR)

    def publish(
        self, filename: str, contents: bytes, max_bytes: int, *, replace: bool = True
    ) -> None:
        self.require()
        _component(filename)
        temporary = f".{filename}.{secrets.token_hex(16)}.tmp"
        handle = None
        publication_attempted = False
        try:
            with self.api.security.descriptor("mutable") as descriptor:
                handle = self.api.open(
                    self.handle,
                    temporary,
                    directory=False,
                    create=True,
                    removable=True,
                    descriptor=descriptor,
                )
            self.api.write(handle, contents)
            self.api.flush(handle)
            _private(self.api, handle)
            # A failed/ambiguous rename may already have changed the namespace.
            # Preserve its target/temporary intent instead of deleting by guess.
            publication_attempted = True
            if not self.api.publish(handle, self.handle, filename, replace=replace):
                raise CoreStorageUnavailable(_ERROR)
            self.api.close(handle)
            handle = None
            self.flush()
            if self.read(filename, max_bytes) != contents:
                raise CoreStorageUnavailable(_ERROR)
        finally:
            if handle is not None:
                if not publication_attempted:
                    with suppress(OSError):
                        self.api.delete(handle)
                self.api.close(handle)


@contextmanager
def private_directory(path: Path, *, missing_ok: bool = False):
    """Retain an existing private directory and its no-reparse ancestors."""
    api = WindowsBootstrapApi()
    try:
        with ExitStack() as stack:
            try:
                root = stack.enter_context(_absolute(api, path))
            except FileNotFoundError:
                if not missing_ok:
                    raise
                root = None
            if root is None:
                yield None
                return
            directory = WindowsBootstrapDirectory(api, root)
            try:
                directory.require()
                yield directory
            finally:
                directory.active = False
    except OSError as exc:
        raise CoreStorageUnavailable(_ERROR) from exc


@contextmanager
def locked_directory(
    path: Path,
    *,
    filename: str,
    exclusive: bool,
    create: bool = False,
    wait: bool = False,
    create_directory: bool = False,
):
    _component(filename)
    api = WindowsBootstrapApi()
    lock = None
    locked = False
    directory = None
    admitted = False
    try:
        with _absolute(api, path, create=create_directory) as root:
            try:
                if create:
                    with api.security.descriptor("mutable") as descriptor:
                        try:
                            lock = api.open(
                                root,
                                filename,
                                directory=False,
                                create=True,
                                writable=True,
                                descriptor=descriptor,
                            )
                        except FileExistsError:
                            lock = api.open(root, filename, directory=False, writable=True)
                else:
                    lock = api.open(root, filename, directory=False, writable=True)
                identity = _private(api, lock).identity
                deadline = time.monotonic() + 5
                while not api.lock(lock, exclusive=exclusive):
                    if not wait or time.monotonic() >= deadline:
                        raise WindowsBootstrapBusyError(
                            "Core runtime or bootstrap custody is busy."
                        )
                    time.sleep(0.01)
                locked = True
                with api.opened(root, filename, directory=False, metadata_only=True) as named:
                    if api.facts(named).identity != identity:
                        raise CoreStorageUnavailable(_ERROR)
                directory = WindowsBootstrapDirectory(api, root)
                directory.require()
                admitted = True
                yield directory
            finally:
                if directory is not None:
                    directory.active = False
                if lock is not None:
                    try:
                        if locked:
                            api.unlock(lock)
                    finally:
                        api.close(lock)
    except OSError as exc:
        if admitted:
            raise
        raise CoreStorageUnavailable(_ERROR) from exc
