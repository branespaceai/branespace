"""Operation-scoped custody for a relevance provider's private SQLite database.

The provider receives a short-lived, bounded SQL facade.  Paths, connections,
migration custody, and transaction outcome classification remain host-private.
This is a hygiene membrane for trusted in-process provider code, not a Python
sandbox.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import math
import sqlite3
import stat
import time
from collections.abc import Callable
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePosixPath
from threading import RLock, get_ident
from typing import Any

from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    applied_plugin_migrations,
    plugin_database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database_access import (
    _PROGRESS_HANDLER_OPCODE_INTERVAL,
    _configure_connection_limits,
    _DatabaseAccessMode,
    _DatabaseTransactionAccess,
    _KnownDatabaseFailure,
    _MaintenanceDatabaseFacade,
    _pragma_integer,
    _ReadDatabaseFacade,
)

RELEVANCE_PROVIDER_DATABASE_UNAVAILABLE_REASON = "relevance provider database unavailable."

_BUSY_TIMEOUT_MS = 250
_DEFAULT_DEADLINE_SECONDS = 5.0
_MAX_DATABASE_GROWTH_BYTES = 64 * 1_048_576
_SHA256 = "sha256:"


class RelevanceProviderDatabaseUnavailable(RuntimeError):
    """Fixed, sanitized failure exposed by the relevance database boundary."""


class RelevanceProviderDatabaseMode(StrEnum):
    READ = "read"
    MAINTENANCE = "maintenance"


class RelevanceProviderDatabaseSessionOutcome(StrEnum):
    KNOWN_READ = "known_read"
    KNOWN_COMMITTED = "known_committed"
    KNOWN_ROLLED_BACK = "known_rolled_back"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True)
class RelevanceProviderDatabaseMigration:
    migration_path: str
    checksum: str

    def __post_init__(self) -> None:
        if (
            type(self.migration_path) is not str
            or not self.migration_path
            or PurePosixPath(self.migration_path).is_absolute()
            or ".." in PurePosixPath(self.migration_path).parts
            or type(self.checksum) is not str
            or len(self.checksum) != 64
            or any(character not in "0123456789abcdef" for character in self.checksum)
        ):
            raise ValueError(RELEVANCE_PROVIDER_DATABASE_UNAVAILABLE_REASON)


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceProviderDatabaseOperationBinding:
    """Content-free identity sealed by the application preparation boundary."""

    provider_id: str
    provider_plugin_id: str
    plugin_version: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    provider_runtime_artifact_digest: str
    operation_binding_digest: str
    mode: RelevanceProviderDatabaseMode
    migrations: tuple[RelevanceProviderDatabaseMigration, ...]

    def __post_init__(self) -> None:
        strings = (
            self.provider_id,
            self.provider_plugin_id,
            self.plugin_version,
            self.activated_manifest_digest,
            self.runtime_artifact_revision,
            self.provider_runtime_artifact_digest,
            self.operation_binding_digest,
        )
        if (
            not all(type(value) is str and value and value == value.strip() for value in strings)
            or type(self.mode) is not RelevanceProviderDatabaseMode
            or type(self.migrations) is not tuple
            or not all(type(item) is RelevanceProviderDatabaseMigration for item in self.migrations)
            or len({item.migration_path for item in self.migrations}) != len(self.migrations)
            or not _digest(self.activated_manifest_digest)
            or not _digest(self.runtime_artifact_revision)
            or not _digest(self.provider_runtime_artifact_digest)
            or not _digest(self.operation_binding_digest)
        ):
            raise ValueError(RELEVANCE_PROVIDER_DATABASE_UNAVAILABLE_REASON)


@dataclass(frozen=True, slots=True)
class RelevanceProviderDatabaseSession:
    ordinal: int
    mode: RelevanceProviderDatabaseMode
    outcome: RelevanceProviderDatabaseSessionOutcome


@dataclass(frozen=True, slots=True)
class RelevanceProviderDatabaseControllerSnapshot:
    sessions: tuple[RelevanceProviderDatabaseSession, ...]
    revoked: bool

    @property
    def outcome_unknown(self) -> bool:
        return any(
            session.outcome is RelevanceProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN
            for session in self.sessions
        )


@dataclass(frozen=True, slots=True)
class _FileIdentity:
    device: int
    inode: int


@dataclass(frozen=True, slots=True, repr=False)
class SQLiteRelevanceProviderDatabaseBinding:
    operation_binding: RelevanceProviderDatabaseOperationBinding
    app_home: Path = field(repr=False)
    database_path: Path = field(repr=False)
    database_identity: _FileIdentity = field(repr=False)
    seal_digest: str = field(repr=False)


def seal_existing_relevance_provider_database(
    *,
    app_home: Path,
    binding: RelevanceProviderDatabaseOperationBinding,
) -> SQLiteRelevanceProviderDatabaseBinding:
    """Seal an existing, exact, migration-current provider-private database."""

    try:
        if type(binding) is not RelevanceProviderDatabaseOperationBinding:
            raise _KnownDatabaseFailure
        home = _existing_directory(app_home)
        database_path = plugin_database_path(home, plugin_id=binding.provider_plugin_id)
        if database_path != database_path.resolve(strict=True):
            raise _KnownDatabaseFailure
        identity = _file_identity(database_path)
        unsealed = SQLiteRelevanceProviderDatabaseBinding(
            operation_binding=binding,
            app_home=home,
            database_path=database_path,
            database_identity=identity,
            seal_digest=_SHA256 + ("0" * 64),
        )
        sealed = SQLiteRelevanceProviderDatabaseBinding(
            operation_binding=binding,
            app_home=home,
            database_path=database_path,
            database_identity=identity,
            seal_digest=_binding_digest(unsealed),
        )
        connection = _open_verified(sealed, mode=RelevanceProviderDatabaseMode.READ)
        connection.close()
        return sealed
    except Exception:
        raise _unavailable() from None


class SQLiteRelevanceProviderDatabaseController:
    """Sequential owner-thread controller for fresh provider transactions."""

    __slots__ = (
        "_active",
        "_binding",
        "_cancelled",
        "_connection",
        "_deadline",
        "_frozen",
        "_in_flight",
        "_lock",
        "_next_ordinal",
        "_owner_thread_id",
        "_revalidate",
        "_sessions",
        "_transaction_deadline_seconds",
        "_transaction_observer",
    )

    def __init__(
        self,
        *,
        binding: SQLiteRelevanceProviderDatabaseBinding,
        cancelled: Callable[[], bool] | None = None,
        revalidate: Callable[[], None] | None = None,
        deadline_seconds: float = _DEFAULT_DEADLINE_SECONDS,
    ) -> None:
        try:
            _revalidate_binding(
                binding,
                allow_rollback_journal=(
                    binding.operation_binding.mode is RelevanceProviderDatabaseMode.READ
                ),
            )
        except Exception:
            raise _unavailable() from None
        if cancelled is not None and not callable(cancelled):
            raise TypeError("cancelled must be callable.")
        if revalidate is not None and not callable(revalidate):
            raise TypeError("revalidate must be callable.")
        if (
            type(deadline_seconds) not in {int, float}
            or isinstance(deadline_seconds, bool)
            or not math.isfinite(float(deadline_seconds))
            or float(deadline_seconds) <= 0
        ):
            raise ValueError("deadline_seconds must be positive and finite.")
        self._active = True
        self._binding = binding
        self._cancelled = cancelled
        self._connection: sqlite3.Connection | None = None
        self._deadline: float | None = None
        self._frozen: RelevanceProviderDatabaseControllerSnapshot | None = None
        self._in_flight = False
        self._lock = RLock()
        self._next_ordinal = 1
        self._owner_thread_id = get_ident()
        self._revalidate = revalidate
        self._sessions: list[RelevanceProviderDatabaseSession] = []
        self._transaction_deadline_seconds = float(deadline_seconds)
        self._transaction_observer = None

    def _set_transaction_observer(self, observer) -> bool:
        """Attach optional host diagnostics before first use; never effect evidence."""
        with self._lock:
            if (
                not callable(observer)
                or not self._active
                or self._in_flight
                or self._next_ordinal != 1
                or get_ident() != self._owner_thread_id
            ):
                return False
            self._transaction_observer = observer
            return True

    @contextmanager
    def _observe_transaction(self):
        finish = None
        with suppress(BaseException):
            if self._transaction_observer is not None:
                finish = self._transaction_observer()
        try:
            yield
        finally:
            with suppress(BaseException):
                if callable(finish):
                    finish()

    @property
    def mode(self) -> RelevanceProviderDatabaseMode:
        return self._binding.operation_binding.mode

    def with_transaction(self, work: Callable[[Any], Any]) -> Any:
        """Run one synchronous callback through a fresh bounded SQL facade."""

        with self._lock:
            if (
                not self._active
                or self._in_flight
                or get_ident() != self._owner_thread_id
                or not callable(work)
                or inspect.iscoroutinefunction(work)
            ):
                self._active = False
                connection = self._connection
                ordinal = None
            else:
                connection = None
                ordinal = self._next_ordinal
                self._next_ordinal += 1
                self._in_flight = True
                self._deadline = time.monotonic() + self._transaction_deadline_seconds
        if connection is not None:
            with suppress(Exception):
                connection.interrupt()
        if ordinal is None:
            raise _unavailable() from None
        with self._observe_transaction():
            try:
                result, outcome = _run_transaction(self, work)
            except _OutcomeUnknown:
                self._finish(
                    ordinal, RelevanceProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN, stop=True
                )
                raise _unavailable() from None
            except BaseException as exc:
                outcome = RelevanceProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK
                self._finish(ordinal, outcome, stop=not isinstance(exc, Exception))
                if isinstance(exc, Exception):
                    raise _unavailable() from None
                raise
            self._finish(ordinal, outcome, stop=False)
            return result

    def freeze_and_revoke(self) -> RelevanceProviderDatabaseControllerSnapshot:
        with self._lock:
            if self._frozen is not None:
                return self._frozen
            self._active = False
            self._transaction_observer = None
            connection = self._connection
            self._frozen = RelevanceProviderDatabaseControllerSnapshot(
                sessions=tuple(self._sessions),
                revoked=True,
            )
            snapshot = self._frozen
        if connection is not None:
            with suppress(Exception):
                connection.interrupt()
        return snapshot

    def interrupt_and_revoke(self) -> RelevanceProviderDatabaseControllerSnapshot:
        return self.freeze_and_revoke()

    def _require_live(self) -> None:
        self._require_transaction_live()
        if self._revalidate is not None:
            try:
                result = self._revalidate()
            except Exception as exc:
                self._request_stop()
                raise _KnownDatabaseFailure from exc
            if result is not None:
                self._request_stop()
                raise _KnownDatabaseFailure
        self._require_transaction_live()

    def _require_transaction_live(self) -> None:
        with self._lock:
            live = self._active and self._in_flight and get_ident() == self._owner_thread_id
        if not live or self._deadline is None or time.monotonic() > self._deadline:
            self._request_stop()
            raise _KnownDatabaseFailure
        if self._cancelled is not None:
            try:
                cancelled = self._cancelled()
            except Exception as exc:
                self._request_stop()
                raise _KnownDatabaseFailure from exc
            if type(cancelled) is not bool or cancelled:
                self._request_stop()
                raise _KnownDatabaseFailure

    def _progress(self) -> int:
        deadline = self._deadline
        if deadline is None or time.monotonic() > deadline:
            self._request_stop()
            return 1
        if self._cancelled is not None:
            try:
                cancelled = self._cancelled()
            except BaseException:
                self._request_stop()
                return 1
            if type(cancelled) is not bool or cancelled:
                self._request_stop()
                return 1
        with self._lock:
            if not self._active or not self._in_flight:
                return 1
        return 0

    def _request_stop(self) -> None:
        with self._lock:
            self._active = False

    def _register_connection(self, connection: sqlite3.Connection) -> None:
        with self._lock:
            if self._connection is not None or not self._active or not self._in_flight:
                raise _KnownDatabaseFailure
            self._connection = connection

    def _unregister_connection(self, connection: sqlite3.Connection) -> None:
        with self._lock:
            if self._connection is connection:
                self._connection = None

    def _finish(
        self,
        ordinal: int,
        outcome: RelevanceProviderDatabaseSessionOutcome,
        *,
        stop: bool,
    ) -> None:
        with self._lock:
            self._sessions.append(
                RelevanceProviderDatabaseSession(ordinal=ordinal, mode=self.mode, outcome=outcome)
            )
            self._in_flight = False
            self._deadline = None
            if stop or outcome is RelevanceProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN:
                self._active = False


class _OutcomeUnknown(RuntimeError):
    pass


class _AccessContext:
    """Expose relevance currentness to the bounded generic SQLite access engine."""

    __slots__ = ("_controller",)

    def __init__(self, controller: SQLiteRelevanceProviderDatabaseController) -> None:
        self._controller = controller

    def _require_live(self) -> None:
        self._controller._require_transaction_live()

    def _progress(self) -> int:
        return self._controller._progress()

    def _request_stop(self) -> None:
        self._controller._request_stop()


class _Facade:
    """Translate the generic access engine into a relevance-only visible type."""

    __slots__ = ("__active", "__delegate", "__maintenance")

    def __init__(self, delegate: Any, *, maintenance: bool) -> None:
        self.__active = True
        self.__delegate = delegate
        self.__maintenance = maintenance

    def fetch_one(self, sql: str, parameters: tuple[Any, ...] = ()) -> tuple[Any, ...] | None:
        return self.__call("fetch_one", sql, parameters)

    def fetch_all(
        self,
        sql: str,
        parameters: tuple[Any, ...] = (),
    ) -> tuple[tuple[Any, ...], ...]:
        return self.__call("fetch_all", sql, parameters)

    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> int:
        if not self.__maintenance:
            raise _unavailable() from None
        return self.__call("execute", sql, parameters)

    def execute_many(self, sql: str, parameter_sets: tuple[tuple[Any, ...], ...]) -> int:
        if not self.__maintenance:
            raise _unavailable() from None
        return self.__call("execute_many", sql, parameter_sets)

    def _revoke(self) -> None:
        self.__active = False
        self.__delegate = None

    def __call(self, method: str, *args: Any) -> Any:
        if not self.__active or self.__delegate is None:
            raise _unavailable() from None
        try:
            return getattr(self.__delegate, method)(*args)
        except Exception:
            raise _unavailable() from None

    def __repr__(self) -> str:
        return "<revocable relevance provider database session>"


def _run_transaction(
    controller: SQLiteRelevanceProviderDatabaseController,
    work: Callable[[Any], Any],
) -> tuple[Any, RelevanceProviderDatabaseSessionOutcome]:
    connection: sqlite3.Connection | None = None
    raw_facade: Any = None
    facade: _Facade | None = None
    transaction_started = False
    commit_dispatched = False
    try:
        controller._require_live()
        connection = _open_verified(controller._binding, mode=controller.mode)
        controller._register_connection(connection)
        connection.set_progress_handler(controller._progress, _PROGRESS_HANDLER_OPCODE_INTERVAL)
        initial_pages = _pragma_integer(connection, "page_count")
        page_size = _pragma_integer(connection, "page_size")
        connection.execute(
            "BEGIN" if controller.mode is RelevanceProviderDatabaseMode.READ else "BEGIN IMMEDIATE"
        )
        transaction_started = True
        access_context = _AccessContext(controller)
        access = _DatabaseTransactionAccess(
            connection=connection,
            context=access_context,
            mode=(
                _DatabaseAccessMode.READ
                if controller.mode is RelevanceProviderDatabaseMode.READ
                else _DatabaseAccessMode.MAINTENANCE
            ),
        )
        connection.set_authorizer(access.authorizer)
        connection.set_progress_handler(access.progress, _PROGRESS_HANDLER_OPCODE_INTERVAL)
        common = {
            "fetch_one": access.fetch_one,
            "fetch_all": access.fetch_all,
            "poison": controller._request_stop,
        }
        raw_facade = (
            _ReadDatabaseFacade(**common)
            if controller.mode is RelevanceProviderDatabaseMode.READ
            else _MaintenanceDatabaseFacade(
                execute=access.execute,
                execute_many=access.execute_many,
                **common,
            )
        )
        facade = _Facade(
            raw_facade,
            maintenance=controller.mode is RelevanceProviderDatabaseMode.MAINTENANCE,
        )
        try:
            result = work(facade)
        finally:
            facade._revoke()
            raw_facade._revoke()
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):
                result.close()
            raise _KnownDatabaseFailure
        access.require_live()
        connection.set_authorizer(None)
        raw_facade = None
        facade = None
        _revalidate_open(
            connection,
            controller._binding,
            mode=controller.mode,
            allow_rollback_journal=True,
        )
        final_pages = _pragma_integer(connection, "page_count")
        if (final_pages - initial_pages) * page_size > _MAX_DATABASE_GROWTH_BYTES:
            raise _KnownDatabaseFailure
        controller._require_live()
        if controller.mode is RelevanceProviderDatabaseMode.READ:
            connection.execute("ROLLBACK")
            transaction_started = False
            _revalidate_open(
                connection,
                controller._binding,
                mode=controller.mode,
                allow_rollback_journal=True,
            )
            return result, RelevanceProviderDatabaseSessionOutcome.KNOWN_READ
        commit_dispatched = True
        connection.execute("COMMIT")
        if connection.in_transaction:
            raise _OutcomeUnknown
        transaction_started = False
        return result, RelevanceProviderDatabaseSessionOutcome.KNOWN_COMMITTED
    except _OutcomeUnknown:
        raise
    except BaseException as exc:
        outcome_unknown = commit_dispatched and (
            connection is None or not connection.in_transaction
        )
        if connection is not None and transaction_started and not outcome_unknown:
            try:
                connection.set_authorizer(None)
                connection.set_progress_handler(None, 0)
                connection.execute("ROLLBACK")
            except BaseException:
                if connection.in_transaction:
                    outcome_unknown = True
        if outcome_unknown:
            raise _OutcomeUnknown from exc
        raise
    finally:
        if facade is not None:
            facade._revoke()
        if raw_facade is not None:
            with suppress(Exception):
                raw_facade._revoke()
        if connection is not None:
            with suppress(Exception):
                connection.set_progress_handler(None, 0)
            with suppress(Exception):
                connection.set_authorizer(None)
            controller._unregister_connection(connection)
            with suppress(Exception):
                connection.close()


def _open_verified(
    binding: SQLiteRelevanceProviderDatabaseBinding,
    *,
    mode: RelevanceProviderDatabaseMode,
) -> sqlite3.Connection:
    # A live writer's rollback journal is compatible with concurrent readers.
    # SQLite's read-only pager owns that distinction: a hot journal requiring
    # recovery fails with SQLITE_READONLY_ROLLBACK instead of repairing it.
    # Keep maintenance admission strict, including its read-only sealing open.
    allow_rollback_journal = (
        mode is RelevanceProviderDatabaseMode.READ
        and binding.operation_binding.mode is RelevanceProviderDatabaseMode.READ
    )
    _revalidate_binding(binding, allow_rollback_journal=allow_rollback_journal)
    sqlite_mode = "ro" if mode is RelevanceProviderDatabaseMode.READ else "rw"
    connection = sqlite3.connect(
        f"{binding.database_path.as_uri()}?mode={sqlite_mode}&cache=private",
        uri=True,
        isolation_level=None,
        timeout=_BUSY_TIMEOUT_MS / 1000,
        cached_statements=0,
    )
    try:
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA trusted_schema = OFF")
        if mode is RelevanceProviderDatabaseMode.READ:
            connection.execute("PRAGMA query_only = ON")
        _configure_connection_limits(connection)
        disable_extension = getattr(connection, "enable_load_extension", None)
        if disable_extension is not None:
            disable_extension(False)
        _revalidate_open(
            connection,
            binding,
            mode=mode,
            allow_rollback_journal=allow_rollback_journal,
        )
        return connection
    except BaseException:
        connection.close()
        raise


def _revalidate_open(
    connection: sqlite3.Connection,
    binding: SQLiteRelevanceProviderDatabaseBinding,
    *,
    mode: RelevanceProviderDatabaseMode,
    allow_rollback_journal: bool,
) -> None:
    _revalidate_binding(
        binding,
        allow_rollback_journal=allow_rollback_journal,
    )
    databases = connection.execute("PRAGMA database_list").fetchall()
    main = [row for row in databases if row[1] == "main"]
    if (
        len(main) != 1
        or any(row[1] not in {"main", "temp"} or (row[1] == "temp" and row[2]) for row in databases)
        or Path(main[0][2]).resolve(strict=True) != binding.database_path
        or _pragma_integer(connection, "foreign_keys") != 1
        or _pragma_integer(connection, "query_only")
        != (1 if mode is RelevanceProviderDatabaseMode.READ else 0)
        or str(connection.execute("PRAGMA journal_mode").fetchone()[0]).casefold() != "delete"
        or tuple(tuple(row) for row in connection.execute("PRAGMA quick_check(1)")) != (("ok",),)
        or connection.execute("PRAGMA foreign_key_check").fetchone() is not None
    ):
        raise _KnownDatabaseFailure
    expected = binding.operation_binding.migrations
    applied = applied_plugin_migrations(connection)
    if len(applied) != len(expected):
        raise _KnownDatabaseFailure
    for sequence, (actual, migration) in enumerate(zip(applied, expected, strict=True), start=1):
        if (
            actual.sequence != sequence
            or actual.migration_path != migration.migration_path
            or actual.name != PurePosixPath(migration.migration_path).stem
            or actual.checksum != migration.checksum
            or actual.plugin_id != binding.operation_binding.provider_plugin_id
        ):
            raise _KnownDatabaseFailure


def _revalidate_binding(
    binding: SQLiteRelevanceProviderDatabaseBinding,
    *,
    allow_rollback_journal: bool,
) -> None:
    if (
        type(binding) is not SQLiteRelevanceProviderDatabaseBinding
        or type(binding.operation_binding) is not RelevanceProviderDatabaseOperationBinding
        or binding.seal_digest != _binding_digest(binding)
        or binding.database_path
        != plugin_database_path(
            binding.app_home,
            plugin_id=binding.operation_binding.provider_plugin_id,
        )
        or _file_identity(binding.database_path) != binding.database_identity
    ):
        raise _KnownDatabaseFailure
    parent = binding.database_path.parent
    while parent != binding.app_home:
        metadata = parent.lstat()
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
            raise _KnownDatabaseFailure
        if parent.parent == parent:
            raise _KnownDatabaseFailure
        parent = parent.parent
    if any(Path(f"{binding.database_path}{suffix}").exists() for suffix in ("-wal", "-shm")):
        raise _KnownDatabaseFailure
    if not allow_rollback_journal and Path(f"{binding.database_path}-journal").exists():
        raise _KnownDatabaseFailure


def _existing_directory(value: Path) -> Path:
    if not isinstance(value, Path):
        raise _KnownDatabaseFailure
    resolved = value.expanduser().resolve(strict=True)
    metadata = resolved.lstat()
    if (
        not resolved.is_absolute()
        or stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISDIR(metadata.st_mode)
    ):
        raise _KnownDatabaseFailure
    return resolved


def _file_identity(path: Path) -> _FileIdentity:
    metadata = path.lstat()
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISREG(metadata.st_mode)
        or metadata.st_nlink != 1
    ):
        raise _KnownDatabaseFailure
    return _FileIdentity(metadata.st_dev, metadata.st_ino)


def _binding_digest(binding: SQLiteRelevanceProviderDatabaseBinding) -> str:
    payload = {
        "protocol": "branespace.relevance_provider_database.sqlite_binding.v1",
        "app_home": str(binding.app_home),
        "database_path": str(binding.database_path),
        "device": binding.database_identity.device,
        "inode": binding.database_identity.inode,
        "operation": {
            "provider_id": binding.operation_binding.provider_id,
            "provider_plugin_id": binding.operation_binding.provider_plugin_id,
            "plugin_version": binding.operation_binding.plugin_version,
            "activated_manifest_digest": binding.operation_binding.activated_manifest_digest,
            "runtime_artifact_revision": binding.operation_binding.runtime_artifact_revision,
            "provider_runtime_artifact_digest": (
                binding.operation_binding.provider_runtime_artifact_digest
            ),
            "operation_binding_digest": binding.operation_binding.operation_binding_digest,
            "mode": binding.operation_binding.mode.value,
            "migrations": [
                {"migration_path": item.migration_path, "checksum": item.checksum}
                for item in binding.operation_binding.migrations
            ],
        },
    }
    return (
        _SHA256
        + hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    )


def _digest(value: str) -> bool:
    return (
        len(value) == 71
        and value.startswith(_SHA256)
        and all(character in "0123456789abcdef" for character in value[len(_SHA256) :])
    )


def _unavailable() -> RelevanceProviderDatabaseUnavailable:
    return RelevanceProviderDatabaseUnavailable(RELEVANCE_PROVIDER_DATABASE_UNAVAILABLE_REASON)


__all__ = (
    "RELEVANCE_PROVIDER_DATABASE_UNAVAILABLE_REASON",
    "RelevanceProviderDatabaseControllerSnapshot",
    "RelevanceProviderDatabaseMigration",
    "RelevanceProviderDatabaseMode",
    "RelevanceProviderDatabaseOperationBinding",
    "RelevanceProviderDatabaseSession",
    "RelevanceProviderDatabaseSessionOutcome",
    "RelevanceProviderDatabaseUnavailable",
    "SQLiteRelevanceProviderDatabaseBinding",
    "SQLiteRelevanceProviderDatabaseController",
    "seal_existing_relevance_provider_database",
)
