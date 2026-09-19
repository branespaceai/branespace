from __future__ import annotations

import sqlite3
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.extensions.registry_sources import (
    PluginRegistrySourceDocument,
    PluginRegistrySourceRecord,
    PluginRegistrySourceStatus,
    PluginRegistrySourceValidationError,
    PluginRegistryTrustedKey,
    validate_plugin_registry_list_limit,
    validate_plugin_registry_source_id,
    validate_plugin_registry_source_revision,
)
from branespace.kernel.ports.extensions.plugin_registry_sources import (
    PluginRegistrySourceStoreRevisionConflict,
    PluginRegistrySourceStoreUniquenessConflict,
)


class PluginRegistrySourceProjectionError(RuntimeError):
    """Raised when the registry-source projection cannot preserve its contract."""


class PluginRegistrySourceReadError(RuntimeError):
    """Raised when the registry-source projection cannot be read safely."""


class SQLitePluginRegistrySourceStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def create(self, *, record: PluginRegistrySourceRecord) -> PluginRegistrySourceRecord:
        if record.status is not PluginRegistrySourceStatus.ACTIVE:
            raise PluginRegistrySourceProjectionError("created registry source must be active.")
        if record.created_at != record.updated_at:
            raise PluginRegistrySourceProjectionError(
                "created registry source timestamps must be equal."
            )
        try:
            self._connection.execute(
                """
                INSERT INTO plugin_registry_sources (
                    source_id, kind, registry_id, display_name, base_url, api_base_url,
                    protocol_version, anonymous_access, enabled, priority,
                    allow_insecure_http, identity_digest, revision, status,
                    created_at, updated_at, deleted_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, NULL)
                """,
                _main_write_values(record),
            )
            self._insert_trusted_keys(record)
        except sqlite3.IntegrityError as exc:
            raise PluginRegistrySourceStoreUniquenessConflict(
                "registry source projection rejected a conflicting identity."
            ) from exc
        return self._required_record(record.source_id)

    def replace(
        self,
        *,
        record: PluginRegistrySourceRecord,
        expected_revision: str,
    ) -> PluginRegistrySourceRecord:
        expected_revision = validate_plugin_registry_source_revision(expected_revision)
        if record.status is not PluginRegistrySourceStatus.ACTIVE:
            raise PluginRegistrySourceProjectionError("replacement registry source must be active.")
        current = self._required_record(record.source_id)
        if (
            current.status is not PluginRegistrySourceStatus.ACTIVE
            or current.revision != expected_revision
        ):
            raise PluginRegistrySourceStoreRevisionConflict(
                "registry source projection revision changed."
            )
        if (
            current.created_at != record.created_at
            or current.document.immutable_identity() != record.document.immutable_identity()
            or record.revision == expected_revision
            or record.updated_at < current.updated_at
        ):
            raise PluginRegistrySourceProjectionError(
                "registry source replacement changed immutable durable identity."
            )
        cursor = self._connection.execute(
            """
            UPDATE plugin_registry_sources
            SET display_name = ?, enabled = ?, priority = ?, revision = ?, updated_at = ?
            WHERE source_id = ? AND status = 'active' AND revision = ?
            """,
            (
                record.document.display_name,
                int(record.document.enabled),
                record.document.priority,
                record.revision,
                record.updated_at,
                record.source_id,
                expected_revision,
            ),
        )
        if cursor.rowcount != 1:
            raise PluginRegistrySourceStoreRevisionConflict(
                "registry source projection revision changed."
            )
        return self._required_record(record.source_id)

    def mark_deleted(
        self,
        *,
        record: PluginRegistrySourceRecord,
        expected_revision: str,
    ) -> PluginRegistrySourceRecord:
        expected_revision = validate_plugin_registry_source_revision(expected_revision)
        if record.status is not PluginRegistrySourceStatus.DELETED:
            raise PluginRegistrySourceProjectionError("registry source tombstone is required.")
        current = self._required_record(record.source_id)
        if (
            current.status is not PluginRegistrySourceStatus.ACTIVE
            or current.revision != expected_revision
        ):
            raise PluginRegistrySourceStoreRevisionConflict(
                "registry source projection revision changed."
            )
        if (
            current.document != record.document
            or current.created_at != record.created_at
            or record.revision == expected_revision
            or record.updated_at < current.updated_at
        ):
            raise PluginRegistrySourceProjectionError(
                "registry source tombstone changed its retained document."
            )
        cursor = self._connection.execute(
            """
            UPDATE plugin_registry_sources
            SET revision = ?, status = 'deleted', updated_at = ?, deleted_at = ?
            WHERE source_id = ? AND status = 'active' AND revision = ?
            """,
            (
                record.revision,
                record.updated_at,
                record.deleted_at,
                record.source_id,
                expected_revision,
            ),
        )
        if cursor.rowcount != 1:
            raise PluginRegistrySourceStoreRevisionConflict(
                "registry source projection revision changed."
            )
        return self._required_record(record.source_id)

    def get(self, source_id: str) -> PluginRegistrySourceRecord | None:
        source_id = validate_plugin_registry_source_id(source_id)
        row = self._connection.execute(
            _SOURCE_SELECT + " WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        return None if row is None else self._record_from_row(row)

    def list_records(
        self,
        *,
        limit: int,
        after_source_id: str | None,
        include_deleted: bool,
    ) -> tuple[PluginRegistrySourceRecord, ...]:
        limit = validate_plugin_registry_list_limit(limit)
        if not isinstance(include_deleted, bool):
            raise PluginRegistrySourceValidationError("include_deleted must be a bool.")
        after = (
            None if after_source_id is None else validate_plugin_registry_source_id(after_source_id)
        )
        clauses: list[str] = []
        values: list[object] = []
        if not include_deleted:
            clauses.append("status = 'active'")
        if after is not None:
            clauses.append("source_id > ?")
            values.append(after)
        where = "" if not clauses else " WHERE " + " AND ".join(clauses)
        rows = self._connection.execute(
            _SOURCE_SELECT + where + " ORDER BY source_id LIMIT ?",
            (*values, limit),
        ).fetchall()
        return tuple(self._record_from_row(row) for row in rows)

    def _insert_trusted_keys(self, record: PluginRegistrySourceRecord) -> None:
        self._connection.executemany(
            """
            INSERT INTO plugin_registry_source_trusted_keys (
                source_id, key_id, algorithm, public_key, fingerprint, status
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                (
                    record.source_id,
                    key.key_id,
                    key.algorithm,
                    key.public_key,
                    key.fingerprint,
                    key.status.value,
                )
                for key in record.document.trusted_keys
            ),
        )

    def _record_from_row(self, row: sqlite3.Row) -> PluginRegistrySourceRecord:
        key_rows = self._connection.execute(
            """
            SELECT key_id, algorithm, public_key, fingerprint, status
            FROM plugin_registry_source_trusted_keys
            WHERE source_id = ?
            ORDER BY key_id
            """,
            (row["source_id"],),
        ).fetchall()
        keys = tuple(
            PluginRegistryTrustedKey(
                key_id=key_row["key_id"],
                algorithm=key_row["algorithm"],
                public_key=key_row["public_key"],
                fingerprint=key_row["fingerprint"],
                status=key_row["status"],
            )
            for key_row in key_rows
        )
        return PluginRegistrySourceRecord(
            source_id=row["source_id"],
            document=PluginRegistrySourceDocument(
                kind=row["kind"],
                registry_id=row["registry_id"],
                display_name=row["display_name"],
                base_url=row["base_url"],
                api_base_url=row["api_base_url"],
                protocol_version=row["protocol_version"],
                anonymous_access=_sqlite_bool("anonymous_access", row["anonymous_access"]),
                enabled=_sqlite_bool("enabled", row["enabled"]),
                priority=row["priority"],
                allow_insecure_http=_sqlite_bool(
                    "allow_insecure_http",
                    row["allow_insecure_http"],
                ),
                identity_digest=row["identity_digest"],
                trusted_keys=keys,
            ),
            revision=row["revision"],
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            deleted_at=row["deleted_at"],
        )

    def _required_record(self, source_id: str) -> PluginRegistrySourceRecord:
        record = self.get(source_id)
        if record is None:
            raise PluginRegistrySourceProjectionError(
                "registry source projection record was not found."
            )
        return record


def read_plugin_registry_sources(
    path: Path,
    *,
    limit: int,
    after_source_id: str | None = None,
    include_deleted: bool = False,
) -> tuple[PluginRegistrySourceRecord, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLitePluginRegistrySourceStore(connection).list_records(
                limit=limit,
                after_source_id=after_source_id,
                include_deleted=include_deleted,
            )
        finally:
            connection.close()
    except (
        OSError,
        sqlite3.Error,
        OverflowError,
        PluginRegistrySourceValidationError,
        PluginRegistrySourceProjectionError,
    ) as exc:
        raise PluginRegistrySourceReadError(
            "plugin registry source projection could not be read."
        ) from exc


def read_plugin_registry_source(
    path: Path,
    *,
    source_id: str,
) -> PluginRegistrySourceRecord | None:
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLitePluginRegistrySourceStore(connection).get(source_id)
        finally:
            connection.close()
    except (
        OSError,
        sqlite3.Error,
        OverflowError,
        PluginRegistrySourceValidationError,
        PluginRegistrySourceProjectionError,
    ) as exc:
        raise PluginRegistrySourceReadError(
            "plugin registry source projection could not be read."
        ) from exc


_SOURCE_SELECT = """
SELECT
    source_id, kind, registry_id, display_name, base_url, api_base_url,
    protocol_version, anonymous_access, enabled, priority,
    allow_insecure_http, identity_digest, revision, status,
    created_at, updated_at, deleted_at
FROM plugin_registry_sources
"""


def _main_write_values(record: PluginRegistrySourceRecord) -> tuple[object, ...]:
    document = record.document
    return (
        record.source_id,
        document.kind.value,
        document.registry_id,
        document.display_name,
        document.base_url,
        document.api_base_url,
        document.protocol_version,
        int(document.anonymous_access),
        int(document.enabled),
        document.priority,
        int(document.allow_insecure_http),
        document.identity_digest,
        record.revision,
        record.created_at,
        record.updated_at,
    )


def _sqlite_bool(field_name: str, value: object) -> bool:
    if type(value) is not int or value not in {0, 1}:
        raise PluginRegistrySourceValidationError(
            f"{field_name} projection value must be SQLite boolean 0 or 1."
        )
    return bool(value)
