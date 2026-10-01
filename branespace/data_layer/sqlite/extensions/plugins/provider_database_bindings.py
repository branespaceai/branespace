"""SQLite binding custody for one plugin-owned provider database."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import stat
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    applied_plugin_migrations,
    plugin_database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database_access import (
    _configure_connection_limits,
    _KnownDatabaseFailure,
    _pragma_integer,
)
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    revalidate_memory_active_generation_pin_database_binding,
    revalidate_memory_revectorization_active_generation_pin_database_binding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MemoryProviderDatabaseBinding,
    MemoryProviderDatabaseMigration,
    MemoryProviderDatabaseMode,
    revalidate_memory_provider_database_binding,
)

_DATABASE_BUSY_TIMEOUT_MS = 250

_MemoryActiveGenerationPinDatabaseBinding = (
    MemoryActiveGenerationPinDatabaseBinding
    | MemoryRevectorizationActiveGenerationPinDatabaseBinding
)


@dataclass(frozen=True, slots=True)
class _SQLiteDatabaseFileIdentity:
    device: int
    inode: int


@dataclass(frozen=True, slots=True)
class SQLiteMemoryProviderDatabaseBinding:
    """Host-only binding to one verified, already-existing plugin database."""

    operation_binding: MemoryProviderDatabaseBinding
    app_home: Path = field(repr=False)
    database_path: Path = field(repr=False)
    database_identity: _SQLiteDatabaseFileIdentity = field(repr=False)
    seal_digest: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class SQLiteMemoryActiveGenerationPinDatabaseBinding:
    """Host-only binding for one verified active-generation preflight read."""

    preflight_binding: _MemoryActiveGenerationPinDatabaseBinding
    app_home: Path = field(repr=False)
    database_path: Path = field(repr=False)
    database_identity: _SQLiteDatabaseFileIdentity = field(repr=False)
    seal_digest: str = field(repr=False)


_SQLiteMemoryDatabaseBinding = (
    SQLiteMemoryProviderDatabaseBinding | SQLiteMemoryActiveGenerationPinDatabaseBinding
)


def _open_unmanaged_existing_database(
    binding: _SQLiteMemoryDatabaseBinding,
    *,
    mode: MemoryProviderDatabaseMode,
) -> sqlite3.Connection:
    # Read-only SQLite can read the committed snapshot alongside a live
    # writer's journal, but cannot recover a hot journal. Write/maintenance
    # bindings retain strict admission, including their read-only sealing.
    allow_rollback_journal = (
        mode is MemoryProviderDatabaseMode.READ
        and _sqlite_binding_mode(binding) is MemoryProviderDatabaseMode.READ
    )
    _revalidate_sqlite_binding(binding, allow_rollback_journal=allow_rollback_journal)
    connection = _connect_existing_database(binding.database_path, mode=mode)
    try:
        _revalidate_open_database(
            connection,
            binding=binding,
            mode=mode,
            allow_rollback_journal=allow_rollback_journal,
        )
        return connection
    except BaseException:
        with suppress(BaseException):
            connection.close()
        raise


def _connect_existing_database(
    path: Path,
    *,
    mode: MemoryProviderDatabaseMode,
) -> sqlite3.Connection:
    sqlite_mode = "ro" if mode is MemoryProviderDatabaseMode.READ else "rw"
    connection = sqlite3.connect(
        f"{path.as_uri()}?mode={sqlite_mode}&cache=private",
        uri=True,
        isolation_level=None,
        timeout=_DATABASE_BUSY_TIMEOUT_MS / 1000,
        cached_statements=0,
    )
    try:
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout = {_DATABASE_BUSY_TIMEOUT_MS}")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA trusted_schema = OFF")
        if mode is MemoryProviderDatabaseMode.READ:
            connection.execute("PRAGMA query_only = ON")
        _configure_connection_limits(connection)
        disable_extension = getattr(connection, "enable_load_extension", None)
        if disable_extension is not None:
            disable_extension(False)
        return connection
    except BaseException:
        connection.close()
        raise


def _revalidate_open_database(
    connection: sqlite3.Connection,
    *,
    binding: _SQLiteMemoryDatabaseBinding,
    mode: MemoryProviderDatabaseMode,
    allow_rollback_journal: bool,
) -> None:
    _revalidate_sqlite_binding(
        binding,
        allow_rollback_journal=allow_rollback_journal,
    )
    database_list = connection.execute("PRAGMA database_list").fetchall()
    main_databases = [row for row in database_list if row[1] == "main"]
    if len(main_databases) != 1 or any(
        row[1] != "main" and (row[1] != "temp" or row[2] != "") for row in database_list
    ):
        raise _KnownDatabaseFailure
    database_path_value = main_databases[0][2]
    if (
        type(database_path_value) is not str
        or Path(database_path_value).resolve(strict=True) != binding.database_path
    ):
        raise _KnownDatabaseFailure
    journal_mode = connection.execute("PRAGMA journal_mode").fetchone()
    if journal_mode is None or str(journal_mode[0]).casefold() != "delete":
        raise _KnownDatabaseFailure
    if _pragma_integer(connection, "foreign_keys") != 1:
        raise _KnownDatabaseFailure
    expected_query_only = 1 if mode is MemoryProviderDatabaseMode.READ else 0
    if _pragma_integer(connection, "query_only") != expected_query_only:
        raise _KnownDatabaseFailure
    integrity = tuple(tuple(row) for row in connection.execute("PRAGMA quick_check(1)"))
    if integrity != (("ok",),):
        raise _KnownDatabaseFailure
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise _KnownDatabaseFailure
    _validate_migration_ledger(connection, binding=binding)


def _validate_migration_ledger(
    connection: sqlite3.Connection,
    *,
    binding: _SQLiteMemoryDatabaseBinding,
) -> None:
    expected_migrations = _sqlite_binding_migrations(binding)
    provider_plugin_id = _sqlite_binding_provider_plugin_id(binding)
    applied = applied_plugin_migrations(connection)
    if len(applied) != len(expected_migrations):
        raise _KnownDatabaseFailure
    for sequence, (actual, expected) in enumerate(
        zip(applied, expected_migrations, strict=True),
        start=1,
    ):
        if (
            type(actual.sequence) is not int
            or actual.sequence != sequence
            or actual.migration_path != expected.migration_path
            or actual.name != PurePosixPath(expected.migration_path).stem
            or actual.checksum != expected.checksum
            or actual.plugin_id != provider_plugin_id
        ):
            raise _KnownDatabaseFailure


def _revalidate_sqlite_binding(
    binding: _SQLiteMemoryDatabaseBinding,
    *,
    allow_rollback_journal: bool,
) -> None:
    if type(binding) is SQLiteMemoryProviderDatabaseBinding:
        revalidate_memory_provider_database_binding(binding.operation_binding)
    elif type(binding) is SQLiteMemoryActiveGenerationPinDatabaseBinding:
        _revalidate_active_generation_pin_preflight_binding(binding.preflight_binding)
    else:
        raise _KnownDatabaseFailure
    if _sqlite_binding_digest(binding) != binding.seal_digest:
        raise _KnownDatabaseFailure
    expected_path = plugin_database_path(
        binding.app_home,
        plugin_id=_sqlite_binding_provider_plugin_id(binding),
    )
    if expected_path != binding.database_path:
        raise _KnownDatabaseFailure
    _revalidate_database_path(
        binding,
        allow_rollback_journal=allow_rollback_journal,
    )


def _revalidate_database_path(
    binding: _SQLiteMemoryDatabaseBinding,
    *,
    allow_rollback_journal: bool,
) -> None:
    database_file = binding.database_path
    file_stat = database_file.lstat()
    if (
        stat.S_ISLNK(file_stat.st_mode)
        or not stat.S_ISREG(file_stat.st_mode)
        or file_stat.st_nlink != 1
        or database_file.resolve(strict=True) != database_file
        or _SQLiteDatabaseFileIdentity(file_stat.st_dev, file_stat.st_ino)
        != binding.database_identity
    ):
        raise _KnownDatabaseFailure
    parent = database_file.parent
    while parent != binding.app_home:
        parent_stat = parent.lstat()
        if stat.S_ISLNK(parent_stat.st_mode) or not stat.S_ISDIR(parent_stat.st_mode):
            raise _KnownDatabaseFailure
        if parent.parent == parent:
            raise _KnownDatabaseFailure
        parent = parent.parent
    home_stat = binding.app_home.lstat()
    if stat.S_ISLNK(home_stat.st_mode) or not stat.S_ISDIR(home_stat.st_mode):
        raise _KnownDatabaseFailure
    if Path(f"{database_file}-wal").exists() or Path(f"{database_file}-shm").exists():
        raise _KnownDatabaseFailure
    if not allow_rollback_journal and Path(f"{database_file}-journal").exists():
        raise _KnownDatabaseFailure


def _normalize_existing_home(value: Path) -> Path:
    if not isinstance(value, Path):
        raise _KnownDatabaseFailure
    expanded = value.expanduser()
    resolved = expanded.resolve(strict=True)
    metadata = resolved.lstat()
    if (
        not resolved.is_absolute()
        or stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISDIR(metadata.st_mode)
    ):
        raise _KnownDatabaseFailure
    return resolved


def _read_database_file_identity(path: Path) -> _SQLiteDatabaseFileIdentity:
    metadata = path.lstat()
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISREG(metadata.st_mode)
        or metadata.st_nlink != 1
    ):
        raise _KnownDatabaseFailure
    return _SQLiteDatabaseFileIdentity(metadata.st_dev, metadata.st_ino)


def _sqlite_binding_digest(binding: _SQLiteMemoryDatabaseBinding) -> str:
    payload = {
        "app_home": str(binding.app_home),
        "database_path": str(binding.database_path),
        "device": binding.database_identity.device,
        "inode": binding.database_identity.inode,
    }
    if type(binding) is SQLiteMemoryProviderDatabaseBinding:
        payload["operation_binding_seal"] = binding.operation_binding.seal_digest
    elif type(binding) is SQLiteMemoryActiveGenerationPinDatabaseBinding:
        preflight = binding.preflight_binding
        if type(preflight) is MemoryActiveGenerationPinDatabaseBinding:
            payload["binding_purpose"] = "memory.active_generation_pin.v1"
        elif type(preflight) is MemoryRevectorizationActiveGenerationPinDatabaseBinding:
            payload["binding_purpose"] = "memory.active_generation_pin.revectorization.v1"
        else:
            raise _KnownDatabaseFailure
        payload["preflight_binding_seal"] = binding.preflight_binding.seal_digest
    else:
        raise _KnownDatabaseFailure
    encoded = json.dumps(payload, allow_nan=False, separators=(",", ":"), sort_keys=True)
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _sqlite_binding_mode(
    binding: _SQLiteMemoryDatabaseBinding,
) -> MemoryProviderDatabaseMode:
    if type(binding) is SQLiteMemoryProviderDatabaseBinding:
        return binding.operation_binding.mode
    if type(binding) is SQLiteMemoryActiveGenerationPinDatabaseBinding:
        return MemoryProviderDatabaseMode.READ
    raise _KnownDatabaseFailure


def _sqlite_binding_provider_plugin_id(
    binding: _SQLiteMemoryDatabaseBinding,
) -> str:
    if type(binding) is SQLiteMemoryProviderDatabaseBinding:
        return binding.operation_binding.provider_plugin_id
    if type(binding) is SQLiteMemoryActiveGenerationPinDatabaseBinding:
        preflight = binding.preflight_binding
        if type(preflight) in (
            MemoryActiveGenerationPinDatabaseBinding,
            MemoryRevectorizationActiveGenerationPinDatabaseBinding,
        ):
            return preflight.provider_plugin_id
        raise _KnownDatabaseFailure
    raise _KnownDatabaseFailure


def _sqlite_binding_migrations(
    binding: _SQLiteMemoryDatabaseBinding,
) -> tuple[MemoryProviderDatabaseMigration, ...]:
    if type(binding) is SQLiteMemoryProviderDatabaseBinding:
        return binding.operation_binding.migrations
    if type(binding) is SQLiteMemoryActiveGenerationPinDatabaseBinding:
        preflight = binding.preflight_binding
        if type(preflight) in (
            MemoryActiveGenerationPinDatabaseBinding,
            MemoryRevectorizationActiveGenerationPinDatabaseBinding,
        ):
            return preflight.migrations
        raise _KnownDatabaseFailure
    raise _KnownDatabaseFailure


def _revalidate_active_generation_pin_preflight_binding(
    binding: _MemoryActiveGenerationPinDatabaseBinding,
) -> None:
    if type(binding) is MemoryActiveGenerationPinDatabaseBinding:
        revalidate_memory_active_generation_pin_database_binding(binding)
        return
    if type(binding) is MemoryRevectorizationActiveGenerationPinDatabaseBinding:
        revalidate_memory_revectorization_active_generation_pin_database_binding(binding)
        return
    raise _KnownDatabaseFailure
