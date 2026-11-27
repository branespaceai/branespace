from __future__ import annotations

import hashlib
import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from dataclasses import dataclass
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Protocol

from branespace.data_layer.common.native_files import resources
from branespace.data_layer.sqlite.transactions.write_queue import (
    SQLiteWriterAdmissionReentry,
    SQLiteWriterAdmissionTimeout,
)

MIGRATION_TABLE = "kernel_migrations"
MIGRATIONS_PACKAGE = "branespace.data_layer.sqlite.migrations"
DATABASE_BUSY_TIMEOUT_MS = 5_000
DATABASE_JOURNAL_MODE = "DELETE"
DEFAULT_DB_FILENAME = "branespace.sqlite3"
DATABASE_OPERATION_ERRORS = (OSError, sqlite3.Error)
MIGRATION_VERSION_PATTERN = re.compile(r"\d{4,}")
TRANSACTION_CONTROL_KEYWORDS = frozenset(
    {"BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE"}
)

type DatabaseConnection = sqlite3.Connection

_SQLITE_ERROR_NAMES = {
    getattr(sqlite3, name): name
    for name in (
        "SQLITE_ERROR",
        "SQLITE_INTERNAL",
        "SQLITE_PERM",
        "SQLITE_ABORT",
        "SQLITE_BUSY",
        "SQLITE_LOCKED",
        "SQLITE_NOMEM",
        "SQLITE_READONLY",
        "SQLITE_INTERRUPT",
        "SQLITE_IOERR",
        "SQLITE_CORRUPT",
        "SQLITE_NOTFOUND",
        "SQLITE_FULL",
        "SQLITE_CANTOPEN",
        "SQLITE_PROTOCOL",
        "SQLITE_EMPTY",
        "SQLITE_SCHEMA",
        "SQLITE_TOOBIG",
        "SQLITE_CONSTRAINT",
        "SQLITE_MISMATCH",
        "SQLITE_MISUSE",
        "SQLITE_NOLFS",
        "SQLITE_AUTH",
        "SQLITE_FORMAT",
        "SQLITE_RANGE",
        "SQLITE_NOTADB",
        "SQLITE_NOTICE",
        "SQLITE_WARNING",
        "SQLITE_BUSY_RECOVERY",
        "SQLITE_BUSY_SNAPSHOT",
        "SQLITE_BUSY_TIMEOUT",
        "SQLITE_LOCKED_SHAREDCACHE",
        "SQLITE_LOCKED_VTAB",
    )
    if hasattr(sqlite3, name)
}
_SQLITE_NATIVE_ERRORS = (
    sqlite3.Error,
    sqlite3.InterfaceError,
    sqlite3.DatabaseError,
    sqlite3.DataError,
    sqlite3.OperationalError,
    sqlite3.IntegrityError,
    sqlite3.InternalError,
    sqlite3.ProgrammingError,
    sqlite3.NotSupportedError,
)


class DatabaseSessionError(RuntimeError):
    """Raised when a SQLite session cannot be opened, used, or closed safely."""

    def __init__(self, message: str, *, sqlite_cause: BaseException | None = None) -> None:
        super().__init__(message)
        code = (
            getattr(sqlite_cause, "sqlite_errorcode", None)
            if type(sqlite_cause) in _SQLITE_NATIVE_ERRORS
            else None
        )
        self._sqlite_error_code = (
            code if type(code) is int and code in _SQLITE_ERROR_NAMES else None
        )

    @property
    def sqlite_error_code(self) -> int | None:
        """Content-free backend diagnostic; not proof that an effect is retryable."""
        return self._sqlite_error_code

    @property
    def sqlite_error_name(self) -> str | None:
        return _SQLITE_ERROR_NAMES.get(self._sqlite_error_code)


def database_error_identity(error: BaseException) -> tuple[str, int | None] | None:
    """Bounded diagnostic identity, including errors caught before session exit.

    This supplies no retry or outcome proof. Never trust arbitrary exception
    attributes, arbitrary subclasses, prose, or native error-name strings. Exact
    host admission failures have a closed name and no synthetic SQLite code.
    """
    if type(error) is SQLiteWriterAdmissionTimeout:
        return "SQLiteWriterAdmissionTimeout", None
    if type(error) is SQLiteWriterAdmissionReentry:
        return "SQLiteWriterAdmissionReentry", None
    if type(error) is DatabaseSessionError:
        code = error.sqlite_error_code
    elif type(error) in _SQLITE_NATIVE_ERRORS:
        code = getattr(error, "sqlite_errorcode", None)
    else:
        return None
    if type(code) is not int or code not in _SQLITE_ERROR_NAMES:
        return None
    return _SQLITE_ERROR_NAMES[code], code


class DatabaseSessionFactory(Protocol):
    """Backend-owned connection lifetime and concrete failure translation."""

    def existing(self) -> AbstractContextManager[DatabaseConnection]: ...

    def readonly(self) -> AbstractContextManager[DatabaseConnection]: ...


@dataclass(frozen=True, slots=True)
class SQLiteDatabaseSessionFactory:
    """Open bounded SQLite sessions without leaking SQLite failures to callers."""

    path: Path
    statement_cache: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path):
            raise TypeError("path must be a Path.")
        if type(self.statement_cache) is not bool:
            raise TypeError("statement_cache must be a bool.")
        object.__setattr__(self, "path", self.path.expanduser().resolve())

    @contextmanager
    def existing(self) -> Iterator[DatabaseConnection]:
        yield from self._session(
            lambda path: connect_existing_database(path, statement_cache=self.statement_cache)
        )

    @contextmanager
    def nonblocking_existing(self) -> Iterator[DatabaseConnection]:
        """Short optional callbacks must not wait on database opening or writes."""
        yield from self._session(
            lambda path: connect_existing_database(
                path, busy_timeout_ms=0, statement_cache=self.statement_cache
            )
        )

    @contextmanager
    def readonly(self, *, wait_for_locks: bool = True) -> Iterator[DatabaseConnection]:
        yield from self._session(
            lambda path: connect_readonly_database(
                path,
                busy_timeout_ms=None if wait_for_locks else 0,
                statement_cache=self.statement_cache,
            )
        )

    def _session(
        self,
        opener: Callable[[Path], DatabaseConnection],
    ) -> Iterator[DatabaseConnection]:
        try:
            with closing(opener(self.path)) as connection:
                yield connection
        except DATABASE_OPERATION_ERRORS as exc:
            raise DatabaseSessionError(
                "database session is unavailable.", sqlite_cause=exc
            ) from exc


class MigrationError(RuntimeError):
    """Raised when a migration cannot be applied safely."""


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AppliedMigration:
    version: str
    name: str
    checksum: str
    applied_at: str


@dataclass(frozen=True)
class DatabaseInitResult:
    path: Path
    applied_count: int


@dataclass(frozen=True)
class DatabaseInspection:
    path: Path
    exists: bool
    reachable: bool
    applied_count: int
    latest_migration: str | None
    tables: frozenset[str]
    migration_problem: str | None = None
    error: str | None = None


def database_path(home: Path) -> Path:
    return home.expanduser().resolve() / "data" / DEFAULT_DB_FILENAME


def connect_database(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(
        path,
        isolation_level=None,
        timeout=DATABASE_BUSY_TIMEOUT_MS / 1000,
    )
    connection.row_factory = sqlite3.Row
    try:
        configure_writable_database_connection(connection, busy_timeout_ms=DATABASE_BUSY_TIMEOUT_MS)
    except Exception:
        connection.close()
        raise
    return connection


def connect_existing_database(
    path: Path,
    *,
    busy_timeout_ms: int | None = None,
    statement_cache: bool = True,
    check_same_thread: bool = True,
) -> sqlite3.Connection:
    if type(statement_cache) is not bool:
        raise TypeError("statement_cache must be a bool.")
    if busy_timeout_ms is None:
        busy_timeout_ms = DATABASE_BUSY_TIMEOUT_MS
    if type(busy_timeout_ms) is not int or not 0 <= busy_timeout_ms <= DATABASE_BUSY_TIMEOUT_MS:
        raise ValueError("database busy timeout is invalid")
    database_file = path.expanduser().resolve()
    connection = sqlite3.connect(
        f"{database_file.as_uri()}?mode=rw",
        uri=True,
        isolation_level=None,
        timeout=busy_timeout_ms / 1000,
        cached_statements=128 if statement_cache else 0,
        check_same_thread=check_same_thread,
    )
    connection.row_factory = sqlite3.Row
    try:
        configure_writable_database_connection(connection, busy_timeout_ms=busy_timeout_ms)
    except Exception:
        connection.close()
        raise
    return connection


def connect_readonly_database(
    path: Path,
    *,
    check_same_thread: bool = True,
    busy_timeout_ms: int | None = None,
    statement_cache: bool = True,
) -> sqlite3.Connection:
    """Open read-only while retaining SQLite's live-database locking.

    A caller disabling thread affinity must serialize use and own the close.
    """

    if type(statement_cache) is not bool:
        raise TypeError("statement_cache must be a bool.")
    if busy_timeout_ms is None:
        busy_timeout_ms = DATABASE_BUSY_TIMEOUT_MS
    if type(busy_timeout_ms) is not int or not 0 <= busy_timeout_ms <= DATABASE_BUSY_TIMEOUT_MS:
        raise ValueError("database busy timeout is invalid")
    database_file = path.expanduser().resolve()
    connection = sqlite3.connect(
        f"{database_file.as_uri()}?mode=ro",
        uri=True,
        isolation_level=None,
        timeout=busy_timeout_ms / 1000,
        check_same_thread=check_same_thread,
        cached_statements=128 if statement_cache else 0,
    )
    connection.row_factory = sqlite3.Row
    try:
        connection.execute(f"PRAGMA busy_timeout = {busy_timeout_ms}")
    except Exception:
        connection.close()
        raise
    return connection


def configure_writable_database_connection(
    connection: sqlite3.Connection, *, busy_timeout_ms: int | None = None
) -> None:
    if busy_timeout_ms is None:
        busy_timeout_ms = DATABASE_BUSY_TIMEOUT_MS
    if type(busy_timeout_ms) is not int or not 0 <= busy_timeout_ms <= DATABASE_BUSY_TIMEOUT_MS:
        raise ValueError("database busy timeout is invalid")
    connection.execute(f"PRAGMA busy_timeout = {busy_timeout_ms}")
    connection.execute("PRAGMA foreign_keys = ON")
    journal_mode_row = connection.execute(
        f"PRAGMA journal_mode = {DATABASE_JOURNAL_MODE}"
    ).fetchone()
    actual_journal_mode = (
        str(journal_mode_row[0]).strip().upper() if journal_mode_row is not None else None
    )
    if actual_journal_mode != DATABASE_JOURNAL_MODE:
        raise sqlite3.DatabaseError(
            "SQLite refused the required journal mode "
            f"{DATABASE_JOURNAL_MODE} (reported {actual_journal_mode!r})."
        )


def initialize_database(home: Path) -> Path:
    return initialize_database_with_result(home).path


def initialize_database_with_result(home: Path) -> DatabaseInitResult:
    app_home = home.expanduser().resolve()
    path = database_path(app_home)
    connection = connect_database(path)
    try:
        applied_count = run_migrations(connection, load_migrations())
    finally:
        connection.close()
    return DatabaseInitResult(path=path, applied_count=applied_count)


def inspect_database(path: Path, *, busy_timeout_ms: int | None = None) -> DatabaseInspection:
    database_file = path.expanduser().resolve()
    if not database_file.is_file():
        return DatabaseInspection(
            path=database_file,
            exists=False,
            reachable=False,
            applied_count=0,
            latest_migration=None,
            tables=frozenset(),
        )

    try:
        expected_migrations = load_migrations()
        connection = connect_readonly_database(database_file, busy_timeout_ms=busy_timeout_ms)
        try:
            tables = frozenset(
                row["name"]
                for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            )
            migrations = applied_migrations(connection)
            migration_problem = migration_compatibility_problem(
                applied=migrations,
                expected=expected_migrations,
            )
        finally:
            connection.close()
    except sqlite3.Error as exc:
        return DatabaseInspection(
            path=database_file,
            exists=True,
            reachable=False,
            applied_count=0,
            latest_migration=None,
            tables=frozenset(),
            error=str(exc),
        )

    return DatabaseInspection(
        path=database_file,
        exists=True,
        reachable=True,
        applied_count=len(migrations),
        latest_migration=migrations[-1].version if migrations else None,
        tables=tables,
        migration_problem=migration_problem,
    )


def load_migrations() -> tuple[Migration, ...]:
    migration_root = resources.files(MIGRATIONS_PACKAGE)
    migrations = []
    for resource in sorted(_migration_resources(migration_root), key=lambda item: item.name):
        version, name = parse_migration_filename(resource.name)
        migrations.append(
            Migration(
                version=version,
                name=name,
                sql=resource.read_text(encoding="utf-8"),
            )
        )
    return tuple(migrations)


def _migration_resources(root: Traversable) -> Iterator[Traversable]:
    for resource in root.iterdir():
        if resource.is_dir():
            yield from _migration_resources(resource)
        elif not resource.is_file():
            raise MigrationError("Migration resource entry is unavailable.")
        elif resource.name.endswith(".sql"):
            yield resource


def parse_migration_filename(filename: str) -> tuple[str, str]:
    stem = filename.removesuffix(".sql")
    version, separator, name = stem.partition("_")
    if not version or not separator or not name:
        raise MigrationError(f"Invalid migration filename: {filename}")
    return version, name


def run_migrations(connection: sqlite3.Connection, migrations: Iterable[Migration]) -> int:
    ensure_migration_table(connection)
    ordered_migrations = prepare_migrations(migrations)
    applied_by_version = {
        migration.version: migration for migration in applied_migrations(connection)
    }
    ordered_by_version = {migration.version: migration for migration in ordered_migrations}

    for applied in applied_by_version.values():
        if applied.version not in ordered_by_version:
            raise MigrationError(
                f"unexpected migration {applied.version}. "
                "Refusing to continue with unknown migration history."
            )

    for migration in ordered_migrations:
        applied = applied_by_version.get(migration.version)
        if applied is not None:
            validate_applied_migration_matches(applied, migration)

    applied_count = 0
    if any(item.version not in applied_by_version for item in ordered_migrations):
        from branespace.data_layer.common.transactions.schema_current.maintenance import invalidate

        invalidate(connection, "sqlite")
    for migration in ordered_migrations:
        if migration.version in applied_by_version:
            continue
        if apply_migration(connection, migration):
            applied_count += 1

    if any(item.name.endswith("plugin_activation_current") for item in ordered_migrations):
        from branespace.data_layer.sqlite.extensions.plugins.store import (
            complete_activation_projection,
        )

        complete_activation_projection(connection)
    if any(item.name.endswith("oauth_ceremony_current") for item in ordered_migrations):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.backfill import (
            complete_projection,
        )

        complete_projection(connection, dialect="sqlite")
    if any(item.name.endswith("oauth_resource_current") for item in ordered_migrations):
        from branespace.data_layer.common.authorization_journal.resource.current_projection import (
            complete_projection as complete_resource_projection,
        )

        complete_resource_projection(connection, dialect="sqlite")
    if any(item.name.endswith("routing_profile_current") for item in ordered_migrations):
        from branespace.data_layer.common.agent_custody.routing_profiles.maintenance import (
            complete_projection as complete_routing_projection,
        )

        complete_routing_projection(connection, dialect="sqlite")
    return applied_count


def prepare_migrations(migrations: Iterable[Migration]) -> tuple[Migration, ...]:
    prepared_migrations = tuple(migrations)
    seen_versions = set()

    for migration in prepared_migrations:
        if not migration.version:
            raise MigrationError("Migration version must not be empty.")
        if MIGRATION_VERSION_PATTERN.fullmatch(migration.version) is None:
            raise MigrationError(f"Migration {migration.version} must use zero-padded digits.")
        if not migration.name:
            raise MigrationError(f"Migration {migration.version} name must not be empty.")
        if migration.version in seen_versions:
            raise MigrationError(f"Duplicate migration version: {migration.version}")
        seen_versions.add(migration.version)

    return tuple(sorted(prepared_migrations, key=migration_sort_key))


def migration_sort_key(migration: Migration) -> tuple[int, str]:
    return (int(migration.version), migration.version)


def apply_migration(connection: sqlite3.Connection, migration: Migration) -> bool:
    statements = split_sql_statements(migration)
    validate_migration_statements(migration, statements)

    try:
        connection.execute("BEGIN IMMEDIATE")
        applied = applied_migration_by_version(connection, migration.version)
        if applied is not None:
            validate_applied_migration_matches(applied, migration)
            connection.execute("COMMIT")
            return False

        for statement in statements:
            connection.execute(statement)
        connection.execute(
            f"""
            INSERT INTO {MIGRATION_TABLE} (version, name, checksum)
            VALUES (?, ?, ?)
            """,
            (migration.version, migration.name, migration.checksum),
        )
        connection.execute("COMMIT")
        return True
    except MigrationError:
        rollback_active_transaction(connection)
        raise
    except sqlite3.Error as exc:
        rollback_active_transaction(connection)
        raise MigrationError(f"Migration {migration.version} failed: {exc}") from exc


def validate_applied_migration_matches(
    applied: AppliedMigration,
    migration: Migration,
) -> None:
    if applied.name != migration.name:
        raise MigrationError(
            f"Migration {migration.version} name mismatch. "
            "Refusing to rewrite applied migration history."
        )
    if applied.checksum != migration.checksum:
        raise MigrationError(
            f"Migration {migration.version} checksum mismatch. "
            "Refusing to rewrite applied migration history."
        )


def migration_compatibility_problem(
    *,
    applied: tuple[AppliedMigration, ...],
    expected: tuple[Migration, ...],
) -> str | None:
    expected_by_version = {migration.version: migration for migration in expected}
    applied_by_version = {migration.version: migration for migration in applied}

    for applied_migration in applied:
        expected_migration = expected_by_version.get(applied_migration.version)
        if expected_migration is None:
            return f"unexpected migration {applied_migration.version}."
        try:
            validate_applied_migration_matches(applied_migration, expected_migration)
        except MigrationError as exc:
            return str(exc)

    for expected_migration in expected:
        if expected_migration.version not in applied_by_version:
            latest_applied = applied[-1].version if applied else "none"
            expected_latest = expected[-1].version if expected else "none"
            return (
                f"missing migration {expected_migration.version}; "
                f"{len(applied)} applied, latest {latest_applied}; "
                f"expected {expected_migration.version} through {expected_latest} "
                f"({len(expected)} total)."
            )

    return None


def split_sql_statements(migration: Migration) -> tuple[str, ...]:
    statements = []
    buffer = []

    for character in migration.sql:
        buffer.append(character)
        # A complete SQLite statement ends at a semicolon. Let SQLite handle
        # quoted/commented semicolons and trigger bodies, but do not repeatedly
        # copy and parse the growing prefix at every other character.
        if character != ";":
            continue
        candidate = "".join(buffer).strip()
        if sqlite3.complete_statement(candidate):
            statements.append(candidate)
            buffer.clear()

    remainder = "".join(buffer).strip()
    if remainder:
        raise MigrationError(f"Migration {migration.version} contains incomplete SQL.")

    return tuple(statement for statement in statements if statement)


def validate_migration_statements(
    migration: Migration,
    statements: tuple[str, ...],
) -> None:
    if not statements:
        raise MigrationError(f"Migration {migration.version} contains no SQL statements.")

    for statement in statements:
        keyword = first_sql_keyword(statement)
        if keyword in TRANSACTION_CONTROL_KEYWORDS:
            raise MigrationError(
                f"Migration {migration.version} must not manage transactions directly."
            )


def first_sql_keyword(statement: str) -> str:
    stripped = strip_leading_sql_comments(statement)
    match = re.match(r"[A-Za-z_]+", stripped)
    return match.group(0).upper() if match else ""


def strip_leading_sql_comments(statement: str) -> str:
    text = statement.lstrip()

    while text:
        if text.startswith("--"):
            newline_index = text.find("\n")
            if newline_index == -1:
                return ""
            text = text[newline_index + 1 :].lstrip()
            continue
        if text.startswith("/*"):
            comment_end = text.find("*/")
            if comment_end == -1:
                return text
            text = text[comment_end + 2 :].lstrip()
            continue
        return text

    return ""


def rollback_active_transaction(connection: sqlite3.Connection) -> None:
    if connection.in_transaction:
        connection.execute("ROLLBACK")


def applied_migrations(connection: sqlite3.Connection) -> tuple[AppliedMigration, ...]:
    if not migration_table_exists(connection):
        return ()

    rows = connection.execute(
        f"""
        SELECT version, name, checksum, applied_at
        FROM {MIGRATION_TABLE}
        ORDER BY CAST(version AS INTEGER), version
        """
    ).fetchall()
    return tuple(
        AppliedMigration(
            version=row["version"],
            name=row["name"],
            checksum=row["checksum"],
            applied_at=row["applied_at"],
        )
        for row in rows
    )


def applied_migration_by_version(
    connection: sqlite3.Connection,
    version: str,
) -> AppliedMigration | None:
    row = connection.execute(
        f"""
        SELECT version, name, checksum, applied_at
        FROM {MIGRATION_TABLE}
        WHERE version = ?
        """,
        (version,),
    ).fetchone()
    if row is None:
        return None
    return AppliedMigration(
        version=row["version"],
        name=row["name"],
        checksum=row["checksum"],
        applied_at=row["applied_at"],
    )


def ensure_migration_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {MIGRATION_TABLE} (
            version TEXT PRIMARY KEY CHECK (length(trim(version)) > 0 AND version = trim(version)),
            name TEXT NOT NULL CHECK (length(trim(name)) > 0 AND name = trim(name)),
            checksum TEXT NOT NULL CHECK (length(trim(checksum)) > 0 AND checksum = trim(checksum)),
            applied_at TEXT NOT NULL CHECK (
                length(trim(applied_at)) > 0
                AND applied_at = trim(applied_at)
            )
                DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        )
        """
    )
    connection.commit()


def migration_table_exists(connection: sqlite3.Connection) -> bool:
    row = connection.execute(
        """
        SELECT 1
        FROM sqlite_master
        WHERE type = 'table' AND name = ?
        """,
        (MIGRATION_TABLE,),
    ).fetchone()
    return row is not None
