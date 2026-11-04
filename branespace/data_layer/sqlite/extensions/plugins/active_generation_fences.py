"""Cross-process fences for provider-private Memory active generations.

The files in this module are coordination artifacts, not durable product
state.  A held SQLite read transaction is the shared side of a fence and a
held ``BEGIN EXCLUSIVE`` transaction is its exclusive side.  SQLite releases
both after process death, while DELETE-journal locking keeps the behavior
portable across the local platforms supported by the host.

Each exact scope uses two persistent, never-unlinked database files:

* a provider-wide file, shared by ordinary scope readers/writers and held
  exclusively while plugin migrations can rewrite provider-private state;
* a scope file, held shared by a preflight owner and exclusively by every
  opaque Observe/revectorization writer for that scope.

Names and the one content-free identity row contain only domain-separated
SHA-256 digests.  The exact managed schema detects key/schema substitution;
reading it acquires SQLite's shared file lock without touching provider data.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from contextlib import suppress
from pathlib import Path
from threading import RLock, get_ident
from typing import TYPE_CHECKING, NoReturn

if TYPE_CHECKING:
    from .windows_generation_fences import WindowsMemoryFenceFile

MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON = (
    "Memory active-generation cross-process fence unavailable."
)

_FENCE_ROOT = ("runs", "coordination", "memory-active-generation-v1")
_DIGEST_DOMAIN = "branespace.memory.active_generation.cross_process_fence.v1"
_FENCE_SCHEMA_VERSION = 1
_FENCE_APPLICATION_ID = 0x42534631
_BUSY_TIMEOUT_MS = 60_000
_PROVIDER_SHARED_SCOPE_SHARED = "provider_shared_scope_shared"
_PROVIDER_SHARED_SCOPE_EXCLUSIVE = "provider_shared_scope_exclusive"
_PROVIDER_EXCLUSIVE = "provider_exclusive"
_IDENTITY_TABLE_SQL = """CREATE TABLE fence_identity (
    singleton INTEGER NOT NULL PRIMARY KEY CHECK (singleton = 1),
    schema_version INTEGER NOT NULL CHECK (schema_version = 1),
    fence_kind TEXT NOT NULL CHECK (fence_kind IN ('provider', 'scope')),
    key_digest TEXT NOT NULL CHECK (length(key_digest) = 64)
) WITHOUT ROWID"""


class MemoryActiveGenerationFenceUnavailable(RuntimeError):
    """Fixed host-facing failure for unavailable cross-process custody."""


class _SQLiteFenceHandle:
    __slots__ = ("connection", "database_identity", "database_path", "exclusive", "native_custody")

    def __init__(
        self,
        *,
        connection: sqlite3.Connection,
        database_path: Path,
        database_identity: tuple[int, int] | None,
        exclusive: bool,
        native_custody: WindowsMemoryFenceFile | None = None,
    ) -> None:
        self.connection = connection
        self.database_path = database_path
        self.database_identity = database_identity
        self.exclusive = exclusive
        self.native_custody = native_custody

    def require_active(self) -> None:
        if not self.connection.in_transaction:
            raise _unavailable()
        if self.native_custody is not None:
            self.native_custody.require_active()
        elif _regular_file_identity(self.database_path) != self.database_identity:
            raise _unavailable()

    def release(self) -> None:
        connection = self.connection
        rollback_failed = False
        try:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
        except BaseException:
            rollback_failed = True
        try:
            connection.close()
        except BaseException:
            raise _unavailable() from None
        if self.native_custody is not None:
            try:
                self.native_custody.release()
            except BaseException:
                raise _unavailable() from None
        if rollback_failed:
            # A successful close releases SQLite's OS locks even when the
            # explicit rollback could not be observed.  Do not claim that the
            # transaction itself had a known terminal result.
            return


class SQLiteMemoryActiveGenerationFenceCustody:
    """Owner-thread-affine use with same-process, cross-thread-safe release."""

    __slots__ = (
        "_handles",
        "_lock",
        "_mode",
        "_owner_pid",
        "_owner_thread_id",
        "_released",
    )

    def __init__(
        self,
        *,
        mode: str,
        handles: tuple[_SQLiteFenceHandle, ...],
    ) -> None:
        if (
            mode
            not in {
                _PROVIDER_SHARED_SCOPE_SHARED,
                _PROVIDER_SHARED_SCOPE_EXCLUSIVE,
                _PROVIDER_EXCLUSIVE,
            }
            or type(handles) is not tuple
            or not handles
            or any(type(handle) is not _SQLiteFenceHandle for handle in handles)
        ):
            raise TypeError(MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON)
        self._mode = mode
        self._handles = handles
        self._owner_pid = os.getpid()
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._released = False
        self._require_active()

    def _require_active(self) -> None:
        failed = False
        with self._lock:
            if (
                self._released
                or os.getpid() != self._owner_pid
                or get_ident() != self._owner_thread_id
            ):
                failed = True
            else:
                try:
                    for handle in self._handles:
                        handle.require_active()
                except BaseException:
                    failed = True
        if failed:
            raise _unavailable()

    def release(self) -> None:
        """Release every held file lock in reverse acquisition order."""

        with self._lock:
            if self._released:
                return
            if os.getpid() != self._owner_pid:
                raise _unavailable()
            self._released = True
            handles = self._handles
        failed = False
        for handle in reversed(handles):
            try:
                handle.release()
            except BaseException:
                failed = True
        if failed:
            raise _unavailable() from None

    def _release_for_sequential_response_construction_cleanup(self) -> None:
        """Retry each unresolved selected-v2 handle without changing v1 release bytes."""

        with self._lock:
            if self._released:
                return
            if os.getpid() != self._owner_pid:
                raise _unavailable()
            remaining: list[_SQLiteFenceHandle] = []
            for handle in reversed(self._handles):
                try:
                    handle.release()
                except BaseException:
                    remaining.append(handle)
            self._handles = tuple(reversed(remaining))
            self._released = not self._handles
        if remaining:
            raise _unavailable() from None

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory active-generation cross-process fence custody>"


def acquire_memory_active_generation_shared_scope_fence(
    *,
    app_home: Path,
    provider_plugin_id: str,
    memory_scope_id: str,
) -> SQLiteMemoryActiveGenerationFenceCustody:
    """Hold provider-shared plus scope-shared custody for a pin owner."""

    return _acquire_hierarchical_fence(
        app_home=app_home,
        provider_plugin_id=provider_plugin_id,
        memory_scope_id=memory_scope_id,
        mode=_PROVIDER_SHARED_SCOPE_SHARED,
    )


def acquire_memory_active_generation_exclusive_scope_fence(
    *,
    app_home: Path,
    provider_plugin_id: str,
    memory_scope_id: str,
) -> SQLiteMemoryActiveGenerationFenceCustody:
    """Hold provider-shared plus scope-exclusive custody for opaque writes."""

    return _acquire_hierarchical_fence(
        app_home=app_home,
        provider_plugin_id=provider_plugin_id,
        memory_scope_id=memory_scope_id,
        mode=_PROVIDER_SHARED_SCOPE_EXCLUSIVE,
    )


def acquire_memory_active_generation_exclusive_provider_fence(
    *,
    app_home: Path,
    provider_plugin_id: str,
) -> SQLiteMemoryActiveGenerationFenceCustody:
    """Hold provider-wide exclusive custody while migrations may rewrite scopes."""

    handles: list[_SQLiteFenceHandle] = []
    try:
        home = _require_home(app_home)
        root = _fence_root(home)
        provider_digest = _fence_digest(
            kind="provider",
            provider_plugin_id=provider_plugin_id,
            memory_scope_id=None,
        )
        handles.append(
            _acquire_file_fence(
                root / f"provider-{provider_digest}.sqlite3",
                exclusive=True,
                fence_kind="provider",
                key_digest=provider_digest,
            )
        )
        return SQLiteMemoryActiveGenerationFenceCustody(
            mode=_PROVIDER_EXCLUSIVE,
            handles=tuple(handles),
        )
    except BaseException:
        _release_handles_no_raise(handles)
    raise _unavailable()


def _acquire_hierarchical_fence(
    *,
    app_home: Path,
    provider_plugin_id: str,
    memory_scope_id: str,
    mode: str,
) -> SQLiteMemoryActiveGenerationFenceCustody:
    handles: list[_SQLiteFenceHandle] = []
    try:
        home = _require_home(app_home)
        root = _fence_root(home)
        provider_digest = _fence_digest(
            kind="provider",
            provider_plugin_id=provider_plugin_id,
            memory_scope_id=None,
        )
        scope_digest = _fence_digest(
            kind="scope",
            provider_plugin_id=provider_plugin_id,
            memory_scope_id=memory_scope_id,
        )
        # Provider-before-scope is the one global lock order.  It lets
        # migrations exclude every scope without making unrelated scopes
        # serialize their ordinary provider-private operations.
        handles.append(
            _acquire_file_fence(
                root / f"provider-{provider_digest}.sqlite3",
                exclusive=False,
                fence_kind="provider",
                key_digest=provider_digest,
            )
        )
        handles.append(
            _acquire_file_fence(
                root / f"scope-{scope_digest}.sqlite3",
                exclusive=mode == _PROVIDER_SHARED_SCOPE_EXCLUSIVE,
                fence_kind="scope",
                key_digest=scope_digest,
            )
        )
        return SQLiteMemoryActiveGenerationFenceCustody(
            mode=mode,
            handles=tuple(handles),
        )
    except BaseException:
        _release_handles_no_raise(handles)
    raise _unavailable()


def _acquire_file_fence(
    database_path: Path,
    *,
    exclusive: bool,
    fence_kind: str,
    key_digest: str,
) -> _SQLiteFenceHandle:
    identity = None
    native_custody = None
    connection: sqlite3.Connection | None = None
    try:
        if os.name == "nt":
            from .windows_generation_fences import WindowsMemoryFenceFile

            native_custody = WindowsMemoryFenceFile(database_path)
        else:
            identity = _ensure_persistent_lock_file(database_path)
        connection = sqlite3.connect(
            f"{database_path.as_uri()}?mode=rw",
            uri=True,
            isolation_level=None,
            timeout=_BUSY_TIMEOUT_MS / 1000,
            check_same_thread=False,
        )
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
        begin = "BEGIN EXCLUSIVE" if exclusive else "BEGIN"
        connection.execute(begin)
        # The first schema read establishes shared custody. Established files
        # are admitted in this one transaction, without a pre-lock warm probe.
        schema = _schema_rows(connection)
        if not schema:
            # Do not upgrade an empty-file reader: concurrent first users must
            # release their read locks before serialized initialization.
            connection.execute("ROLLBACK")
            _initialize_empty_identity(
                connection,
                fence_kind=fence_kind,
                key_digest=key_digest,
            )
            connection.execute(begin)
            schema = _schema_rows(connection)
        journal = connection.execute("PRAGMA journal_mode").fetchone()
        if journal is None or str(journal[0]).strip().upper() != "DELETE":
            raise sqlite3.DatabaseError("coordination database refused DELETE journal mode")
        _validate_identity(
            connection,
            fence_kind=fence_kind,
            key_digest=key_digest,
            schema=schema,
        )
        if not connection.in_transaction:
            raise sqlite3.DatabaseError("coordination database identity changed")
        if native_custody is not None:
            native_custody.require_active()
        elif _regular_file_identity(database_path) != identity:
            raise sqlite3.DatabaseError("coordination database identity changed")
        return _SQLiteFenceHandle(
            connection=connection,
            database_path=database_path,
            database_identity=identity,
            exclusive=exclusive,
            native_custody=native_custody,
        )
    except BaseException:
        if connection is not None:
            with suppress(BaseException):
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
            with suppress(BaseException):
                connection.close()
        if native_custody is not None:
            with suppress(BaseException):
                native_custody.release()
        raise


def _initialize_empty_identity(
    connection: sqlite3.Connection,
    *,
    fence_kind: str,
    key_digest: str,
) -> None:
    """Serialize first use after the caller releases its empty-file read.

    Another creator may have initialized the file while we waited. Validate
    that exact identity instead of repairing or replacing existing content.
    The caller then acquires its own shared or exclusive custody afresh.
    """
    if fence_kind not in {"provider", "scope"} or not _is_sha256(key_digest):
        raise sqlite3.DatabaseError("coordination database key is invalid")
    connection.execute("BEGIN IMMEDIATE")
    try:
        schema = _schema_rows(connection)
        if not schema:
            if (
                _pragma_integer(connection, "application_id") != 0
                or _pragma_integer(connection, "user_version") != 0
            ):
                raise sqlite3.DatabaseError("empty coordination database identity is invalid")
            connection.execute(_IDENTITY_TABLE_SQL)
            connection.execute(f"PRAGMA application_id = {_FENCE_APPLICATION_ID}")
            connection.execute(f"PRAGMA user_version = {_FENCE_SCHEMA_VERSION}")
            connection.execute(
                """INSERT INTO fence_identity (
                    singleton, schema_version, fence_kind, key_digest
                ) VALUES (1, ?, ?, ?)""",
                (_FENCE_SCHEMA_VERSION, fence_kind, key_digest),
            )
        _validate_identity(
            connection,
            fence_kind=fence_kind,
            key_digest=key_digest,
        )
        # A competing creator may already hold a shared fence. If it won,
        # this transaction wrote nothing; COMMIT would needlessly request
        # exclusive custody and wait for that valid reader to release.
        connection.execute("ROLLBACK" if schema else "COMMIT")
    except BaseException:
        if connection.in_transaction:
            with suppress(BaseException):
                connection.execute("ROLLBACK")
        raise


def _validate_identity(
    connection: sqlite3.Connection,
    *,
    fence_kind: str,
    key_digest: str,
    schema: tuple[tuple[object, ...], ...] | None = None,
) -> None:
    if schema is None:
        schema = _schema_rows(connection)
    if (
        _pragma_integer(connection, "application_id") != _FENCE_APPLICATION_ID
        or _pragma_integer(connection, "user_version") != _FENCE_SCHEMA_VERSION
        or schema != (("table", "fence_identity", "fence_identity", _IDENTITY_TABLE_SQL),)
    ):
        raise sqlite3.DatabaseError("coordination database schema is invalid")
    columns = tuple(
        tuple(row) for row in connection.execute("PRAGMA table_info(fence_identity)").fetchall()
    )
    if columns != (
        (0, "singleton", "INTEGER", 1, None, 1),
        (1, "schema_version", "INTEGER", 1, None, 0),
        (2, "fence_kind", "TEXT", 1, None, 0),
        (3, "key_digest", "TEXT", 1, None, 0),
    ):
        raise sqlite3.DatabaseError("coordination database columns are invalid")
    identity = tuple(
        tuple(row)
        for row in connection.execute(
            """SELECT singleton, schema_version, fence_kind, key_digest
            FROM fence_identity ORDER BY singleton"""
        ).fetchall()
    )
    if identity != ((1, _FENCE_SCHEMA_VERSION, fence_kind, key_digest),):
        raise sqlite3.DatabaseError("coordination database identity is invalid")
    integrity = connection.execute("PRAGMA quick_check").fetchall()
    if tuple(tuple(row) for row in integrity) != (("ok",),):
        raise sqlite3.DatabaseError("coordination database integrity is invalid")


def _schema_rows(connection: sqlite3.Connection) -> tuple[tuple[object, ...], ...]:
    rows = connection.execute(
        """SELECT type, name, tbl_name, sql FROM sqlite_schema
        WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"""
    ).fetchall()
    return tuple(tuple(row) for row in rows)


def _pragma_integer(connection: sqlite3.Connection, name: str) -> int:
    row = connection.execute(f"PRAGMA {name}").fetchone()
    if row is None or type(row[0]) is not int:
        raise sqlite3.DatabaseError(f"coordination database {name} is invalid")
    return row[0]


def _is_sha256(value: str) -> bool:
    return (
        type(value) is str
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _ensure_persistent_lock_file(path: Path) -> tuple[int, int]:
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor: int | None = None
    try:
        descriptor = os.open(path, flags, 0o600)
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_nlink != 1
            or _owned_by_another_user(opened)
            or opened.st_mode & 0o077
        ):
            raise OSError("coordination file custody is unsafe")
        listed = path.lstat()
        if (listed.st_dev, listed.st_ino) != (opened.st_dev, opened.st_ino):
            raise OSError("coordination file identity changed while opening")
        return (opened.st_dev, opened.st_ino)
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _fence_root(app_home: Path) -> Path:
    if os.name == "nt":
        # The native file owner creates and validates these exact directories
        # while retaining no-reparse ancestor handles through SQLite custody.
        return app_home.joinpath(*_FENCE_ROOT)
    parent = app_home
    for name in _FENCE_ROOT:
        parent = parent / name
        parent.mkdir(mode=0o700, exist_ok=True)
        metadata = parent.lstat()
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or _owned_by_another_user(metadata)
            or metadata.st_mode & 0o022
            or parent.resolve(strict=True) != parent
        ):
            raise OSError("coordination directory custody is unsafe")
    return parent


def _require_home(app_home: Path) -> Path:
    if not isinstance(app_home, Path):
        raise TypeError("app_home must be a Path")
    home = app_home
    metadata = home.lstat()
    if (
        not home.is_absolute()
        or not stat.S_ISDIR(metadata.st_mode)
        or _owned_by_another_user(metadata)
        or home.resolve(strict=True) != home
    ):
        raise OSError("home custody is unsafe")
    return home


def _fence_digest(
    *,
    kind: str,
    provider_plugin_id: str,
    memory_scope_id: str | None,
) -> str:
    provider = _key_component("provider_plugin_id", provider_plugin_id)
    scope = None if memory_scope_id is None else _key_component("memory_scope_id", memory_scope_id)
    if kind not in {"provider", "scope"} or (kind == "scope") != (scope is not None):
        raise ValueError("active-generation fence kind is invalid")
    encoded = json.dumps(
        {
            "domain": _DIGEST_DOMAIN,
            "kind": kind,
            "memory_scope_id": scope,
            "provider_plugin_id": provider,
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _key_component(name: str, value: str) -> str:
    if type(value) is not str or not value or len(value) > 512 or "\x00" in value:
        raise ValueError(f"{name} is invalid")
    value.encode("utf-8", errors="strict")
    return value


def _regular_file_identity(path: Path) -> tuple[int, int]:
    metadata = path.lstat()
    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_nlink != 1
        or _owned_by_another_user(metadata)
        or metadata.st_mode & 0o077
    ):
        raise OSError("coordination file custody is unsafe")
    return (metadata.st_dev, metadata.st_ino)


def _owned_by_another_user(metadata: os.stat_result) -> bool:
    effective_user_id = getattr(os, "geteuid", None)
    return callable(effective_user_id) and metadata.st_uid != effective_user_id()


def _release_handles_no_raise(handles: list[_SQLiteFenceHandle]) -> None:
    for handle in reversed(handles):
        with suppress(BaseException):
            handle.release()


def _unavailable() -> MemoryActiveGenerationFenceUnavailable:
    return MemoryActiveGenerationFenceUnavailable(MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON)


__all__: tuple[str, ...] = ()
