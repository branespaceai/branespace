"""Checksummed packaged forward migrations; each native DDL and receipt is atomic."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from functools import lru_cache

from branespace.data_layer.common.native_files import resources
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration


@dataclass(frozen=True, slots=True)
class PostgreSQLMigration:
    version: str
    name: str
    source: str

    @property
    def checksum(self):
        return hashlib.sha256(self.source.encode()).hexdigest()


@lru_cache(maxsize=64)
def _require_plain_forward_script(source: str) -> None:
    """Recognize transaction controls outside SQL literals, bodies and comments.

    This is a deliberately bounded package validator, not a SQL query parser.
    Connections explicitly enable standard-conforming strings; E strings retain
    their PostgreSQL backslash escaping.

    Memoize only this pure validation of exact, immutable packaged SQL text.
    Resource bytes, layout, manifest and database history are still read afresh.
    """
    if not source or len(source.encode()) > 1024 * 1024:
        raise ConversationStorageError("PostgreSQL migration resource is invalid.")
    index, visible = 0, []
    while index < len(source):
        if source.startswith("--", index):
            end = source.find("\n", index)
            index = len(source) if end < 0 else end + 1
            visible.append(" ")
        elif source.startswith("/*", index):
            depth, index = 1, index + 2
            while depth and index < len(source):
                if source.startswith("/*", index):
                    depth, index = depth + 1, index + 2
                elif source.startswith("*/", index):
                    depth, index = depth - 1, index + 2
                else:
                    index += 1
            if depth:
                raise ConversationStorageError("PostgreSQL migration comment is incomplete.")
            visible.append(" ")
        elif source[index] in "\"'":
            escaped = (
                source[index] == "'"
                and index > 0
                and source[index - 1] in "eE"
                and (index < 2 or not (source[index - 2].isalnum() or source[index - 2] == "_"))
            )
            quote, index = source[index], index + 1
            while index < len(source):
                if escaped and source[index] == "\\":
                    index += 2
                    continue
                if source[index] == quote:
                    index += 1
                    if index < len(source) and source[index] == quote:
                        index += 1
                        continue
                    break
                index += 1
            else:
                raise ConversationStorageError("PostgreSQL migration literal is incomplete.")
            visible.append(" quoted ")
        elif source[index] == "$":
            if index and (source[index - 1].isalnum() or source[index - 1] in "_$"):
                raise ConversationStorageError(
                    "PostgreSQL migration dollar identifiers are unsupported."
                )
            match = re.match(r"\$(?:[A-Za-z_][A-Za-z_0-9]*)?\$", source[index:])
            if match is None:
                raise ConversationStorageError("PostgreSQL migration quoting is unsupported.")
            tag = match.group()
            end = source.find(tag, index + len(tag))
            if end < 0:
                raise ConversationStorageError("PostgreSQL migration body is incomplete.")
            index = end + len(tag)
            visible.append(" quoted ")
        else:
            visible.append(source[index])
            index += 1
    for statement in "".join(visible).split(";"):
        words = re.findall(r"[A-Za-z_]+", statement.upper())
        if words and words[0] in {
            "ABORT",
            "BEGIN",
            "START",
            "COMMIT",
            "END",
            "ROLLBACK",
            "SAVEPOINT",
            "RELEASE",
            "PREPARE",
        }:
            raise ConversationStorageError("PostgreSQL migrations cannot control transactions.")


_MIGRATION_GROUPS = (
    "baseline",
    "context",
    "oauth",
    "substrate",
    "lifecycle",
    "agents",
    "relevance",
)


def _migration_resources(directory):
    """Only the fixed, flat domain groups may contain executable resources."""
    message = "PostgreSQL migration resource layout is invalid."
    try:
        entries = tuple(directory.iterdir())
        if len(entries) > 64:
            raise ConversationStorageError(message)
        groups = {item.name: item for item in entries if item.name in _MIGRATION_GROUPS}
        if set(groups) != set(_MIGRATION_GROUPS) or any(
            not group.is_dir() for group in groups.values()
        ):
            raise ConversationStorageError(message)
        for item in entries:
            if item.name in groups:
                continue
            if item.name == "__pycache__" and item.is_dir():
                cached = tuple(item.iterdir())
                if len(cached) > 64 or any(
                    not child.is_file() or not child.name.endswith(".pyc") for child in cached
                ):
                    raise ConversationStorageError(message)
            elif not item.is_file() or item.name.endswith(".sql"):
                raise ConversationStorageError(message)
        selected = []
        for name in _MIGRATION_GROUPS:
            children = tuple(groups[name].iterdir())
            if len(children) > 1024 or any(not child.is_file() for child in children):
                raise ConversationStorageError(message)
            selected.extend(child for child in children if child.name.endswith(".sql"))
        return tuple(selected)
    except OSError, ValueError:
        raise ConversationStorageError(message) from None


def load_migrations() -> tuple[PostgreSQLMigration, ...]:
    directory = resources.files("branespace.data_layer.postgresql.migrations")
    migrations = []
    versions = set()
    for item in _migration_resources(directory):
        match = re.fullmatch(r"(\d{4,})_([a-z0-9_]+)\.sql", item.name)
        if match is None or int(match[1]) in versions:
            raise ConversationStorageError("PostgreSQL migration resource identity is invalid.")
        versions.add(int(match[1]))
        source = item.read_text(encoding="utf-8")
        _require_plain_forward_script(source)
        migrations.append(PostgreSQLMigration(match[1], match[2], source))
    if not migrations:
        raise ConversationStorageError("PostgreSQL migration resources are unavailable.")
    return tuple(sorted(migrations, key=lambda item: (int(item.version), item.version)))


def manifest_digest(migrations=None) -> str:
    migrations = load_migrations() if migrations is None else migrations
    payload = [(item.version, item.name, item.checksum) for item in migrations]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def require_migration_history(
    connection,
    *,
    complete: bool,
    migrations: tuple[PostgreSQLMigration, ...] | None = None,
) -> tuple[PostgreSQLMigration, ...]:
    expected = load_migrations() if migrations is None else migrations
    rows = connection.execute(
        "SELECT version, name, checksum FROM core_schema_migrations ORDER BY version::BIGINT, version"
    ).fetchall()
    if len(rows) > len(expected) or (complete and len(rows) != len(expected)):
        raise ConversationStorageError("PostgreSQL Core schema requires explicit maintenance.")
    for row, item in zip(rows, expected, strict=False):
        if row != {"version": item.version, "name": item.name, "checksum": item.checksum}:
            raise ConversationStorageError("PostgreSQL Core migration history is incompatible.")
    return expected[len(rows) :]


def run_forward_migrations(connection, *, migrations=None) -> int:
    from psycopg.pq import TransactionStatus

    migrations = load_migrations() if migrations is None else tuple(migrations)
    pending = require_migration_history(connection, complete=False, migrations=migrations)
    if pending:
        from branespace.data_layer.common.transactions.schema_current.maintenance import invalidate

        invalidate(connection, "postgresql")
    for item in pending:
        with connection.transaction():
            connection.execute(item.source)
            if connection.info.transaction_status != TransactionStatus.INTRANS:
                raise ConversationStorageError("PostgreSQL migration transaction is unsettled.")
            connection.execute(
                "INSERT INTO core_schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                (item.version, item.name, item.checksum),
            )
    require_migration_history(connection, complete=True, migrations=migrations)
    if any(item.name.endswith("plugin_activation_current") for item in migrations):
        from branespace.data_layer.postgresql.extensions.plugins import (
            complete_activation_projection,
        )

        complete_activation_projection(connection)
    if any(item.name.endswith("oauth_ceremony_current") for item in migrations):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.backfill import (
            complete_projection,
        )

        complete_projection(connection, dialect="postgresql")
    if any(item.name.endswith("oauth_resource_current") for item in migrations):
        from branespace.data_layer.common.authorization_journal.resource.current_projection import (
            complete_projection as complete_resource_projection,
        )

        complete_resource_projection(connection, dialect="postgresql")
    if any(item.name.endswith("routing_profile_current") for item in migrations):
        from branespace.data_layer.common.agent_custody.routing_profiles.maintenance import (
            complete_projection as complete_routing_projection,
        )

        complete_routing_projection(connection, dialect="postgresql")
    return len(pending)


@dataclass(frozen=True, slots=True)
class PostgreSQLRecoverySource:
    migration_digest: str
    catalog_digest: str
    tables: tuple[str, ...]
    sequences: tuple[str, ...]
    archive_roster_digest: str
    archive_object_count: int
    transformations: tuple[CoreStorageMigration, ...]

    @property
    def catalog_profile(self):
        return dict(
            schema_version=1,
            postgres_major=17,
            migration_digest=self.migration_digest,
            catalog_digest=self.catalog_digest,
            tables=list(self.tables),
            sequences=list(self.sequences),
        )

    @property
    def archive_profile(self):
        from branespace.data_layer.postgresql.database.native_tools import TOOL_VERSION

        return dict(
            schema_version=1,
            tool_version=TOOL_VERSION,
            object_count=self.archive_object_count,
            roster_digest=self.archive_roster_digest,
        )


# Release-owned declarations only. No prior migration becomes supported merely
# because it is a prefix. Tests declare one additive transition in disposable code.
APPROVED_RECOVERY_SOURCES: tuple[PostgreSQLRecoverySource, ...] = ()


@dataclass(frozen=True, slots=True)
class PostgreSQLRecoveryCatalog:
    declaration: PostgreSQLRecoverySource
    source: tuple[PostgreSQLMigration, ...]
    target: tuple[PostgreSQLMigration, ...]

    @property
    def source_digest(self):
        return manifest_digest(self.source)

    @property
    def target_digest(self):
        return manifest_digest(self.target)

    @property
    def transformation_digest(self):
        return storage_payload_digest([asdict(item) for item in self.declaration.transformations])


def forward_recovery_catalog(source_digest):
    sources = [item for item in APPROVED_RECOVERY_SOURCES if item.migration_digest == source_digest]
    if len(sources) != 1 or not sources[0].transformations:
        raise CoreStorageUnavailable(
            "PostgreSQL backup has no declared forward schema recovery route."
        )
    source = sources[0]
    target = load_migrations()
    count = len(target) - len(source.transformations)
    if (
        count < 1
        or manifest_digest(target[:count]) != source_digest
        or tuple(
            CoreStorageMigration(item.version, item.name, item.checksum) for item in target[count:]
        )
        != source.transformations
    ):
        raise CoreStorageUnavailable(
            "PostgreSQL recovery declarations differ from trusted migrations."
        )
    return PostgreSQLRecoveryCatalog(source, target[:count], target)
