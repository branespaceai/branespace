from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import stat
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from branespace.data_layer.sqlite.database.manager import (
    DATABASE_BUSY_TIMEOUT_MS,
    configure_writable_database_connection,
)
from branespace.kernel.domain.extensions.plugins import (
    validate_lifecycle_identifier,
    validate_lifecycle_string,
    validate_lifecycle_version,
    validate_migration_path,
)

PLUGIN_DATABASE_FILENAME = "plugin.sqlite3"
PLUGIN_MIGRATION_TABLE = "branespace_plugin_migrations"
PLUGIN_DATABASE_ROOT = ("data", "plugins")
PLUGIN_MIGRATION_TRANSACTION_CONTROL_KEYWORDS = frozenset(
    {"BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE"}
)
PLUGIN_MIGRATION_LEDGER_REFERENCE = re.compile(
    rf"\b{re.escape(PLUGIN_MIGRATION_TABLE)}\b",
    re.IGNORECASE,
)
PLUGIN_MIGRATION_LOAD_EXTENSION = re.compile(r"\bload_extension\s*\(", re.IGNORECASE)


class PluginMigrationError(RuntimeError):
    """Raised when a plugin-owned migration cannot be applied safely."""


@dataclass(frozen=True)
class PluginMigration:
    migration_path: str
    sql: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "migration_path",
            validate_migration_path(self.migration_path),
        )
        object.__setattr__(self, "sql", validate_migration_sql(self.sql))

    @property
    def name(self) -> str:
        return PurePosixPath(self.migration_path).stem

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AppliedPluginMigration:
    sequence: int
    migration_path: str
    name: str
    checksum: str
    plugin_id: str
    plugin_version: str
    manifest_digest: str
    applied_at: str


def plugin_database_path(home: Path, *, plugin_id: str) -> Path:
    normalized_plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
    app_home = home.expanduser().resolve()
    return (
        app_home
        / PLUGIN_DATABASE_ROOT[0]
        / PLUGIN_DATABASE_ROOT[1]
        / normalized_plugin_id
        / PLUGIN_DATABASE_FILENAME
    )


def connect_plugin_database(path: Path) -> sqlite3.Connection:
    database_file = validate_canonical_plugin_database_path(path)
    before_identity = validate_plugin_database_file_custody(database_file)
    try:
        database_file.parent.mkdir(parents=True, exist_ok=True)
        validate_canonical_plugin_database_path(database_file)
        connection = sqlite3.connect(
            database_file,
            isolation_level=None,
            timeout=DATABASE_BUSY_TIMEOUT_MS / 1000,
        )
    except (OSError, sqlite3.Error) as exc:
        raise PluginMigrationError("plugin database could not be opened safely.") from exc

    connection.row_factory = sqlite3.Row
    try:
        opened_identity = require_plugin_database_file_custody(database_file)
        if before_identity is not None and opened_identity != before_identity:
            raise PluginMigrationError("plugin database identity changed while opening.")
        configure_writable_database_connection(connection)
        enable_load_extension = getattr(connection, "enable_load_extension", None)
        if enable_load_extension is not None:
            with suppress(sqlite3.Error):
                enable_load_extension(False)
        if require_plugin_database_file_custody(database_file) != opened_identity:
            raise PluginMigrationError("plugin database identity changed while configuring.")
    except PluginMigrationError:
        connection.close()
        raise
    except (OSError, sqlite3.Error) as exc:
        connection.close()
        raise PluginMigrationError("plugin database could not be configured safely.") from exc
    return connection


def validate_canonical_plugin_database_path(path: Path) -> Path:
    if not isinstance(path, Path):
        raise PluginMigrationError("plugin database path must be a Path.")
    database_file = path.expanduser()
    if not database_file.is_absolute():
        raise PluginMigrationError("plugin database path must be absolute and canonical.")
    if database_file.is_symlink():
        raise PluginMigrationError("plugin database must not be a symbolic link.")
    try:
        resolved = database_file.resolve(strict=False)
    except OSError as exc:
        raise PluginMigrationError("plugin database path could not be resolved safely.") from exc
    if resolved != database_file:
        raise PluginMigrationError(
            "plugin database path must be canonical and contain no symbolic links."
        )
    return database_file


def validate_plugin_database_file_custody(
    database_file: Path,
) -> tuple[int, int] | None:
    try:
        file_status = database_file.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise PluginMigrationError(
            "plugin database identity could not be inspected safely."
        ) from exc
    return validate_plugin_database_file_status(file_status)


def require_plugin_database_file_custody(database_file: Path) -> tuple[int, int]:
    identity = validate_plugin_database_file_custody(database_file)
    if identity is None:
        raise PluginMigrationError("plugin database disappeared while opening.")
    return identity


def validate_plugin_database_file_status(file_status: os.stat_result) -> tuple[int, int]:
    if stat.S_ISLNK(file_status.st_mode):
        raise PluginMigrationError("plugin database must not be a symbolic link.")
    if not stat.S_ISREG(file_status.st_mode):
        raise PluginMigrationError("plugin database must be a regular file.")
    if file_status.st_nlink != 1:
        raise PluginMigrationError("plugin database must not have hard links.")
    return (file_status.st_dev, file_status.st_ino)


def load_plugin_migrations(
    *,
    plugin_root: Path,
    migration_paths: Iterable[str],
) -> tuple[PluginMigration, ...]:
    source_root = plugin_root.expanduser().resolve()
    migrations = []
    for migration_path in migration_paths:
        normalized_migration_path = validate_migration_path(migration_path)
        relative_path = PurePosixPath(normalized_migration_path)
        migration_file = source_root.joinpath(*relative_path.parts).resolve()
        if not migration_file.is_relative_to(source_root):
            raise PluginMigrationError(
                f"plugin migration path escapes plugin root: {normalized_migration_path}"
            )
        if not migration_file.is_file():
            raise PluginMigrationError(f"plugin migration file missing: {migration_file}")
        try:
            migration_sql = migration_file.read_text(encoding="utf-8")
        except OSError as exc:
            raise PluginMigrationError(str(exc)) from exc
        migrations.append(
            PluginMigration(
                migration_path=normalized_migration_path,
                sql=migration_sql,
            )
        )
    return tuple(migrations)


def run_plugin_migrations(
    connection: sqlite3.Connection,
    *,
    plugin_id: str,
    plugin_version: str,
    manifest_digest: str,
    migrations: Iterable[PluginMigration],
) -> int:
    normalized_plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
    normalized_plugin_version = validate_lifecycle_version(plugin_version)
    normalized_manifest_digest = validate_lifecycle_string("manifest_digest", manifest_digest)
    ensure_plugin_migration_table(connection)

    ordered_migrations = prepare_plugin_migrations(migrations)
    applied_migrations = applied_plugin_migrations(connection)
    validate_applied_plugin_migration_prefix(
        applied=applied_migrations,
        declared=ordered_migrations,
        plugin_id=normalized_plugin_id,
    )

    applied_count = 0
    for migration in ordered_migrations[len(applied_migrations) :]:
        if apply_plugin_migration(
            connection,
            plugin_id=normalized_plugin_id,
            plugin_version=normalized_plugin_version,
            manifest_digest=normalized_manifest_digest,
            migration=migration,
        ):
            applied_count += 1

    validate_applied_plugin_migration_prefix(
        applied=applied_plugin_migrations(connection),
        declared=ordered_migrations,
        plugin_id=normalized_plugin_id,
    )

    return applied_count


def prepare_plugin_migrations(migrations: Iterable[PluginMigration]) -> tuple[PluginMigration, ...]:
    prepared_migrations = tuple(migrations)
    seen_paths = set()
    for migration in prepared_migrations:
        if migration.migration_path in seen_paths:
            raise PluginMigrationError(f"duplicate plugin migration: {migration.migration_path}")
        seen_paths.add(migration.migration_path)
    return prepared_migrations


def validate_migration_sql(value: str) -> str:
    if not isinstance(value, str):
        raise PluginMigrationError("plugin migration SQL must be a string.")
    sql = value.strip()
    if not sql:
        raise PluginMigrationError("plugin migration SQL must not be empty.")
    return sql


def apply_plugin_migration(
    connection: sqlite3.Connection,
    *,
    plugin_id: str,
    plugin_version: str,
    manifest_digest: str,
    migration: PluginMigration,
) -> bool:
    statements = split_plugin_sql_statements(migration)
    validate_plugin_migration_statements(migration, statements)

    try:
        connection.execute("BEGIN IMMEDIATE")
        applied = applied_plugin_migration_by_path(connection, migration.migration_path)
        if applied is not None:
            validate_applied_plugin_migration_matches(
                applied,
                migration,
                plugin_id=plugin_id,
            )
            connection.execute("COMMIT")
            return False

        connection.set_authorizer(plugin_migration_authorizer)
        try:
            for statement in statements:
                connection.execute(statement)
        finally:
            connection.set_authorizer(None)

        connection.execute(
            f"""
            INSERT INTO {PLUGIN_MIGRATION_TABLE} (
                migration_path,
                name,
                checksum,
                plugin_id,
                plugin_version,
                manifest_digest
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                migration.migration_path,
                migration.name,
                migration.checksum,
                plugin_id,
                plugin_version,
                manifest_digest,
            ),
        )
        connection.execute("COMMIT")
        return True
    except PluginMigrationError:
        connection.set_authorizer(None)
        rollback_active_transaction(connection)
        raise
    except sqlite3.Error as exc:
        connection.set_authorizer(None)
        rollback_active_transaction(connection)
        raise PluginMigrationError(
            f"Plugin migration {migration.migration_path} failed: {exc}"
        ) from exc


def validate_applied_plugin_migration_matches(
    applied: AppliedPluginMigration,
    migration: PluginMigration,
    *,
    plugin_id: str | None = None,
) -> None:
    if plugin_id is not None and applied.plugin_id != plugin_id:
        raise PluginMigrationError(
            f"Plugin migration {migration.migration_path} owner mismatch. "
            "Refusing cross-plugin migration history."
        )
    if applied.name != migration.name:
        raise PluginMigrationError(
            f"Plugin migration {migration.migration_path} name mismatch. "
            "Refusing to rewrite applied plugin migration history."
        )
    if applied.checksum != migration.checksum:
        raise PluginMigrationError(
            f"Plugin migration {migration.migration_path} checksum mismatch. "
            "Refusing to rewrite applied plugin migration history."
        )


def validate_applied_plugin_migration_prefix(
    *,
    applied: tuple[AppliedPluginMigration, ...],
    declared: tuple[PluginMigration, ...],
    plugin_id: str,
) -> None:
    if len(applied) > len(declared):
        raise PluginMigrationError(
            "plugin migration ledger is longer than the declared migration history."
        )
    for expected_sequence, (applied_migration, declared_migration) in enumerate(
        zip(applied, declared, strict=False),
        start=1,
    ):
        if applied_migration.sequence != expected_sequence:
            raise PluginMigrationError(
                "plugin migration ledger sequence must be contiguous from one."
            )
        if applied_migration.migration_path != declared_migration.migration_path:
            raise PluginMigrationError(
                "plugin migration ledger must be an exact ordered prefix of declarations."
            )
        validate_applied_plugin_migration_matches(
            applied_migration,
            declared_migration,
            plugin_id=plugin_id,
        )


def split_plugin_sql_statements(migration: PluginMigration) -> tuple[str, ...]:
    statements = []
    buffer = []

    for character in migration.sql:
        buffer.append(character)
        candidate = "".join(buffer).strip()
        if sqlite3.complete_statement(candidate):
            statements.append(candidate)
            buffer.clear()

    remainder = "".join(buffer).strip()
    if remainder:
        raise PluginMigrationError(
            f"Plugin migration {migration.migration_path} contains incomplete SQL."
        )

    return tuple(statement for statement in statements if statement)


def validate_plugin_migration_statements(
    migration: PluginMigration,
    statements: tuple[str, ...],
) -> None:
    if not statements:
        raise PluginMigrationError(f"Plugin migration {migration.migration_path} contains no SQL.")

    for statement in statements:
        keyword = first_sql_keyword(statement)
        if keyword in PLUGIN_MIGRATION_TRANSACTION_CONTROL_KEYWORDS:
            raise PluginMigrationError(
                f"Plugin migration {migration.migration_path} must not manage transactions directly."
            )
        if keyword == "ATTACH":
            raise PluginMigrationError(
                f"Plugin migration {migration.migration_path} must not attach databases."
            )
        if keyword == "DETACH":
            raise PluginMigrationError(
                f"Plugin migration {migration.migration_path} must not detach databases."
            )
        if keyword == "PRAGMA":
            raise PluginMigrationError(
                f"Plugin migration {migration.migration_path} must not execute pragmas."
            )
        if PLUGIN_MIGRATION_LOAD_EXTENSION.search(statement):
            raise PluginMigrationError(
                f"Plugin migration {migration.migration_path} must not load extensions."
            )
        if PLUGIN_MIGRATION_LEDGER_REFERENCE.search(statement):
            raise PluginMigrationError(
                f"Plugin migration {migration.migration_path} "
                "must not access the plugin migration ledger."
            )


def plugin_migration_authorizer(
    action_code: int,
    arg1: str | None,
    arg2: str | None,
    _database_name: str | None,
    _trigger_name: str | None,
) -> int:
    if action_code in {sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_PRAGMA}:
        return sqlite3.SQLITE_DENY

    if action_code == sqlite3.SQLITE_FUNCTION:
        function_name = (arg1 or arg2 or "").lower()
        if function_name == "load_extension":
            return sqlite3.SQLITE_DENY

    if arg1 == PLUGIN_MIGRATION_TABLE or arg2 == PLUGIN_MIGRATION_TABLE:
        return sqlite3.SQLITE_DENY

    return sqlite3.SQLITE_OK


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


def applied_plugin_migrations(
    connection: sqlite3.Connection,
) -> tuple[AppliedPluginMigration, ...]:
    if not plugin_migration_table_exists(connection):
        return ()

    rows = connection.execute(
        f"""
        SELECT
            sequence,
            migration_path,
            name,
            checksum,
            plugin_id,
            plugin_version,
            manifest_digest,
            applied_at
        FROM {PLUGIN_MIGRATION_TABLE}
        ORDER BY sequence
        """
    ).fetchall()
    return tuple(
        AppliedPluginMigration(
            sequence=row["sequence"],
            migration_path=row["migration_path"],
            name=row["name"],
            checksum=row["checksum"],
            plugin_id=row["plugin_id"],
            plugin_version=row["plugin_version"],
            manifest_digest=row["manifest_digest"],
            applied_at=row["applied_at"],
        )
        for row in rows
    )


def applied_plugin_migration_by_path(
    connection: sqlite3.Connection,
    migration_path: str,
) -> AppliedPluginMigration | None:
    row = connection.execute(
        f"""
        SELECT
            sequence,
            migration_path,
            name,
            checksum,
            plugin_id,
            plugin_version,
            manifest_digest,
            applied_at
        FROM {PLUGIN_MIGRATION_TABLE}
        WHERE migration_path = ?
        """,
        (migration_path,),
    ).fetchone()
    if row is None:
        return None
    return AppliedPluginMigration(
        sequence=row["sequence"],
        migration_path=row["migration_path"],
        name=row["name"],
        checksum=row["checksum"],
        plugin_id=row["plugin_id"],
        plugin_version=row["plugin_version"],
        manifest_digest=row["manifest_digest"],
        applied_at=row["applied_at"],
    )


def ensure_plugin_migration_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {PLUGIN_MIGRATION_TABLE} (
            sequence INTEGER PRIMARY KEY,
            migration_path TEXT NOT NULL UNIQUE CHECK (
                length(trim(migration_path)) > 0
                AND migration_path = trim(migration_path)
            ),
            name TEXT NOT NULL CHECK (length(trim(name)) > 0 AND name = trim(name)),
            checksum TEXT NOT NULL CHECK (
                length(trim(checksum)) > 0
                AND checksum = trim(checksum)
            ),
            plugin_id TEXT NOT NULL CHECK (
                length(trim(plugin_id)) > 0
                AND plugin_id = trim(plugin_id)
            ),
            plugin_version TEXT NOT NULL CHECK (
                length(trim(plugin_version)) > 0
                AND plugin_version = trim(plugin_version)
            ),
            manifest_digest TEXT NOT NULL CHECK (
                length(trim(manifest_digest)) > 0
                AND manifest_digest = trim(manifest_digest)
            ),
            applied_at TEXT NOT NULL CHECK (
                length(trim(applied_at)) > 0
                AND applied_at = trim(applied_at)
            )
                DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        )
        """
    )
    connection.commit()


def plugin_migration_table_exists(connection: sqlite3.Connection) -> bool:
    row = connection.execute(
        """
        SELECT 1
        FROM sqlite_master
        WHERE type = 'table' AND name = ?
        """,
        (PLUGIN_MIGRATION_TABLE,),
    ).fetchone()
    return row is not None


def rollback_active_transaction(connection: sqlite3.Connection) -> None:
    if connection.in_transaction:
        connection.execute("ROLLBACK")
