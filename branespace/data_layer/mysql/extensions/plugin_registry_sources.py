from contextlib import closing, contextmanager

from pymysql import Connection, IntegrityError

from branespace.data_layer.mysql.database.statements import execute as native_execute
from branespace.data_layer.mysql.database.statements import iter_rows
from branespace.data_layer.mysql.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.data_layer.mysql.substrate.events import _event as event_from_row
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.extensions.registry_sources import (
    MAX_TRUSTED_KEYS,
    PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,
    PLUGIN_REGISTRY_SOURCE_DELETED_EVENT_TYPE,
    PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE,
    PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE,
    PluginRegistrySourceDocument,
    PluginRegistrySourceRecord,
    PluginRegistrySourceStatus,
    PluginRegistrySourceValidationError,
    PluginRegistryTrustedKey,
    validate_plugin_registry_list_limit,
    validate_plugin_registry_source_id,
    validate_plugin_registry_source_revision,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.ports.extensions.plugin_registry_sources import (
    PluginRegistrySourceProjectionError,
    PluginRegistrySourceStoreRevisionConflict,
    PluginRegistrySourceStoreUniquenessConflict,
)
from branespace.kernel.services.extensions.plugin_registry_sources.facts import (
    validate_registry_source_transition,
)


class MySQLPluginRegistrySourceStore:
    def __init__(self, connection: Connection, transactions: MySQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def create(self, *, record: PluginRegistrySourceRecord) -> PluginRegistrySourceRecord:
        self._require_write()
        with self._transactions.savepoint():
            if record.status is not PluginRegistrySourceStatus.ACTIVE:
                raise PluginRegistrySourceProjectionError("created registry source must be active.")
            if record.created_at != record.updated_at:
                raise PluginRegistrySourceProjectionError(
                    "created registry source timestamps must be equal."
                )
            self._require_pending(record, None)
            try:
                native_execute(
                    self._connection,
                    (
                        "\n                INSERT INTO plugin_registry_sources (\n           "
                        "         source_id, kind, registry_id, display_name, base_url, "
                        "api_base_url,\n                    protocol_version, "
                        "anonymous_access, enabled, priority,\n                    "
                        "allow_insecure_http, identity_digest, revision, status,\n          "
                        "          created_at, updated_at, deleted_at\n                )\n   "
                        "             VALUES (%(1)s, %(2)s, %(3)s, %(4)s, %(5)s, %(6)s, "
                        "%(7)s, %(8)s, %(9)s, %(10)s, %(11)s, %(12)s, %(13)s, 'active', "
                        "%(14)s, %(15)s, NULL)\n                "
                    ),
                    native_bindings(_main_write_values(record)),
                )
                self._insert_trusted_keys(record)
            except IntegrityError as exc:
                raise PluginRegistrySourceStoreUniquenessConflict(
                    "registry source projection rejected a conflicting identity."
                ) from exc
            return self._required_record(record.source_id)

    def replace(
        self, *, record: PluginRegistrySourceRecord, expected_revision: str
    ) -> PluginRegistrySourceRecord:
        self._require_write()
        with self._transactions.savepoint():
            expected_revision = validate_plugin_registry_source_revision(expected_revision)
            if record.status is not PluginRegistrySourceStatus.ACTIVE:
                raise PluginRegistrySourceProjectionError(
                    "replacement registry source must be active."
                )
            current = self._required_projection(record.source_id)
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
                or (record.updated_at < current.updated_at)
            ):
                raise PluginRegistrySourceProjectionError(
                    "registry source replacement changed immutable durable identity."
                )
            self._require_pending(record, current)
            cursor = native_execute(
                self._connection,
                (
                    "\n            UPDATE plugin_registry_sources\n            SET "
                    "display_name = %(1)s, enabled = %(2)s, priority = %(3)s, revision = "
                    "%(4)s, updated_at = %(5)s\n            WHERE source_id = %(6)s AND "
                    "status = 'active' AND revision = %(7)s\n            "
                ),
                native_bindings(
                    (
                        record.document.display_name,
                        int(record.document.enabled),
                        record.document.priority,
                        record.revision,
                        record.updated_at,
                        record.source_id,
                        expected_revision,
                    )
                ),
            )
            if cursor != 1:
                raise PluginRegistrySourceStoreRevisionConflict(
                    "registry source projection revision changed."
                )
            return self._required_record(record.source_id)

    def mark_deleted(
        self, *, record: PluginRegistrySourceRecord, expected_revision: str
    ) -> PluginRegistrySourceRecord:
        self._require_write()
        with self._transactions.savepoint():
            expected_revision = validate_plugin_registry_source_revision(expected_revision)
            if record.status is not PluginRegistrySourceStatus.DELETED:
                raise PluginRegistrySourceProjectionError("registry source tombstone is required.")
            current = self._required_projection(record.source_id)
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
                or (record.updated_at < current.updated_at)
            ):
                raise PluginRegistrySourceProjectionError(
                    "registry source tombstone changed its retained document."
                )
            self._require_pending(record, current)
            cursor = native_execute(
                self._connection,
                (
                    "\n            UPDATE plugin_registry_sources\n            SET revision "
                    "= %(1)s, status = 'deleted', updated_at = %(2)s, deleted_at = %(3)s\n  "
                    "          WHERE source_id = %(4)s AND status = 'active' AND revision "
                    "= %(5)s\n            "
                ),
                native_bindings(
                    (
                        record.revision,
                        record.updated_at,
                        record.deleted_at,
                        record.source_id,
                        expected_revision,
                    )
                ),
            )
            if cursor != 1:
                raise PluginRegistrySourceStoreRevisionConflict(
                    "registry source projection revision changed."
                )
            return self._required_record(record.source_id)

    @contextmanager
    def _read_scope(self):
        with self._transactions.coherent_read():
            yield

    def _require_write(self):
        self._transactions.require_writable(self._connection)

    def _history(self, source_id):
        try:
            return self._validated_history(source_id)
        except PluginRegistrySourceValidationError, EventValidationError:
            raise PluginRegistrySourceProjectionError(
                "Registry canonical history is invalid."
            ) from None

    def _validated_history(self, source_id):
        previous = None
        penultimate = None
        after = 0
        while True:
            records = native_rows(
                self._connection,
                (
                    f"SELECT * FROM events WHERE "
                    f"{_EVENT_WHERE}"
                    f" AND ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.source_id')) "
                    f"COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' "
                    f"THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                    f"LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.source_id')) COLLATE "
                    f"utf8mb4_0900_bin)) END)='string' AND "
                    f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.source_id')) COLLATE "
                    f"utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = %(source_id)s) AND "
                    f"sequence>%(after_sequence)s ORDER BY sequence LIMIT 64"
                ),
                {"source_id": source_id, "after_sequence": after},
            )
            if not records:
                return (penultimate, previous)
            for record in records:
                penultimate = previous
                previous = validate_registry_source_transition(previous, event_from_row(record))
                after = record["sequence"]

    def _require_pending(self, record, current):
        penultimate, latest = self._history(record.source_id)
        if penultimate != current or latest != record:
            raise PluginRegistrySourceProjectionError(
                "Registry projection mutation lacks its exact canonical transition."
            )

    def _projection(self, source_id):
        row = native_row(
            self._connection,
            (
                "\nSELECT\n    source_id, kind, registry_id, display_name, base_url, "
                "api_base_url,\n    protocol_version, anonymous_access, enabled, priority,\n "
                "   allow_insecure_http, identity_digest, revision, status,\n    "
                "created_at, updated_at, deleted_at\nFROM plugin_registry_sources\n WHERE "
                "source_id = %(1)s"
            ),
            native_bindings((source_id,)),
        )
        try:
            return None if row is None else self._record_from_row(row)
        except PluginRegistrySourceValidationError:
            raise PluginRegistrySourceProjectionError("Registry projection is invalid.") from None

    def _required_projection(self, source_id):
        current = self._projection(source_id)
        if current is None:
            raise PluginRegistrySourceProjectionError("Registry projection record is missing.")
        return current

    def get(self, source_id: str) -> PluginRegistrySourceRecord | None:
        source_id = validate_plugin_registry_source_id(source_id)
        with self._read_scope():
            projected = self._projection(source_id)
            _, canonical = self._history(source_id)
            if canonical != projected:
                raise PluginRegistrySourceProjectionError(
                    "Registry projection and canonical history disagree."
                )
            return projected

    def list_records(
        self, *, limit: int, after_source_id: str | None, include_deleted: bool
    ) -> tuple[PluginRegistrySourceRecord, ...]:
        limit = validate_plugin_registry_list_limit(limit)
        if not isinstance(include_deleted, bool):
            raise PluginRegistrySourceValidationError("include_deleted must be a bool.")
        after = (
            None if after_source_id is None else validate_plugin_registry_source_id(after_source_id)
        )
        with self._read_scope():
            records = []
            with closing(
                iter_rows(
                    self._connection,
                    (
                        f"SELECT source_id FROM (SELECT source_id FROM "
                        f"plugin_registry_sources UNION SELECT (CASE WHEN CHAR_LENGTH(CASE "
                        f"WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.source_id')) "
                        f"COLLATE utf8mb4_0900_bin)='STRING' THEN "
                        f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.source_id')) COLLATE "
                        f"utf8mb4_0900_bin) END)<=48 THEN CASE WHEN "
                        f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$.source_id')) COLLATE "
                        f"utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload"
                        f"_json, '$.source_id')) COLLATE utf8mb4_0900_bin) END END) AS "
                        f"source_id FROM events WHERE "
                        f"{_EVENT_WHERE}"
                        f") inventory WHERE (%(after_id)s IS NULL OR source_id>%(after_id)s "
                        f"OR source_id IS NULL) ORDER BY source_id"
                    ),
                    {"after_id": after},
                )
            ) as candidates:
                for row in candidates:
                    try:
                        source_id = validate_plugin_registry_source_id(row["source_id"])
                    except PluginRegistrySourceValidationError:
                        raise PluginRegistrySourceProjectionError(
                            "Registry inventory is invalid."
                        ) from None
                    record = self.get(source_id)
                    if record is None:
                        raise PluginRegistrySourceProjectionError("Registry inventory disappeared.")
                    if include_deleted or record.status is PluginRegistrySourceStatus.ACTIVE:
                        records.append(record)
                        if len(records) == limit:
                            break
            return tuple(records)

    def _insert_trusted_keys(self, record: PluginRegistrySourceRecord) -> None:
        for key in record.document.trusted_keys:
            native_execute(
                self._connection,
                (
                    "INSERT INTO plugin_registry_source_trusted_keys "
                    "(source_id,key_id,algorithm,public_key,fingerprint,status) VALUES "
                    "(%(source_id)s,%(key_id)s,%(algorithm)s,%(public_key)s,%(fingerprint)s"
                    ",%(status)s)"
                ),
                {
                    "source_id": record.source_id,
                    "key_id": key.key_id,
                    "algorithm": key.algorithm,
                    "public_key": key.public_key,
                    "fingerprint": key.fingerprint,
                    "status": key.status.value,
                },
            )

    def _record_from_row(self, row) -> PluginRegistrySourceRecord:
        key_rows = native_rows(
            self._connection,
            (
                "\n            SELECT key_id, algorithm, public_key, fingerprint, status\n   "
                "         FROM plugin_registry_source_trusted_keys\n            WHERE "
                "source_id = %(1)s\n            ORDER BY key_id LIMIT %(2)s\n            "
            ),
            native_bindings((row["source_id"], MAX_TRUSTED_KEYS + 1)),
        )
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
                anonymous_access=_mysql_bool("anonymous_access", row["anonymous_access"]),
                enabled=_mysql_bool("enabled", row["enabled"]),
                priority=row["priority"],
                allow_insecure_http=_mysql_bool("allow_insecure_http", row["allow_insecure_http"]),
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


_SOURCE_SELECT = (
    "\nSELECT\n    source_id, kind, registry_id, display_name, base_url, api_base_url,\n    "
    "protocol_version, anonymous_access, enabled, priority,\n    allow_insecure_http, "
    "identity_digest, revision, status,\n    created_at, updated_at, deleted_at\nFROM "
    "plugin_registry_sources\n"
)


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


def _mysql_bool(field_name: str, value: object) -> bool:
    if type(value) is not int or value not in (0, 1):
        raise PluginRegistrySourceValidationError(
            f"{field_name} projection value must be an MySQL boolean."
        )
    return bool(value)


_EVENT_WHERE = (
    f"(event_type IN ('{PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE}', "
    f"'{PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE}', "
    f"'{PLUGIN_REGISTRY_SOURCE_DELETED_EVENT_TYPE}') "
    f"OR source = '{PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE}')"
)
