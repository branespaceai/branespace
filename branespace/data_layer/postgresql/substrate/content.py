"""Exact structured payloads in the selected PostgreSQL transaction, never JSONB reserialization."""

from branespace.data_layer.transactions.phase import repository_write
from branespace.kernel.domain.substrate.objects import (
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    StoredObject,
    require_content_read_limit,
    require_structured_content_reference,
    structured_content_identity,
    verified_structured_content,
)


class PostgreSQLStructuredContentStore:
    def __init__(self, connection, transactions, *, require_readable):
        self._connection = connection
        self._transactions = transactions
        self._require_readable = require_readable

    def publish(self, *, brane_id, schema_id, content, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        require_structured_content_reference(brane_id, schema_id)
        stored, text = structured_content_identity(content)
        with repository_write(self, scope):
            if (
                self._connection.execute("SELECT 1 FROM branes WHERE id=%s", (brane_id,)).fetchone()
                is None
            ):
                raise ObjectNotFoundError("Structured content parent is unavailable.")
            row = self._connection.execute(
                "SELECT size_bytes, substring(payload_text,1,%s) AS payload_text "
                "FROM structured_content_objects WHERE object_id=%s",
                (stored.size_bytes, stored.object_id.value),
            ).fetchone()
            if row is None:
                self._connection.execute(
                    "INSERT INTO structured_content_objects (object_id,size_bytes,payload_text) "
                    "VALUES (%s,%s,%s)",
                    (stored.object_id.value, stored.size_bytes, text),
                )
            elif (
                verified_structured_content(stored.object_id, row["size_bytes"], row["payload_text"])
                != content
            ):
                raise ObjectStoreIntegrityError("Structured content identity conflicts.")
            reference = self._connection.execute(
                "SELECT schema_id FROM structured_content_references WHERE brane_id=%s AND object_id=%s",
                (brane_id, stored.object_id.value),
            ).fetchone()
            if reference is None:
                self._connection.execute(
                    "INSERT INTO structured_content_references (brane_id,object_id,schema_id) "
                    "VALUES (%s,%s,%s)",
                    (brane_id, stored.object_id.value, schema_id),
                )
            elif reference["schema_id"] != schema_id:
                raise ObjectStoreIntegrityError("Structured content reference conflicts.")
            return stored

    def read(self, *, brane_id, schema_id, object_id, max_bytes):
        self._require_readable()
        require_structured_content_reference(brane_id, schema_id)
        require_content_read_limit(max_bytes)
        row = self._connection.execute(
            "SELECT o.size_bytes, CASE WHEN o.size_bytes<=%s "
            "THEN substring(o.payload_text,1,%s) END AS payload_text "
            "FROM structured_content_objects o JOIN structured_content_references r "
            "ON r.object_id=o.object_id WHERE r.brane_id=%s AND r.schema_id=%s AND r.object_id=%s",
            (max_bytes, max_bytes, brane_id, schema_id, object_id.value),
        ).fetchone()
        if row is None:
            raise ObjectNotFoundError("Referenced structured content is unavailable.")
        if row["size_bytes"] > max_bytes:
            return None
        return verified_structured_content(object_id, row["size_bytes"], row["payload_text"])

    def inspect_reference(self, *, brane_id, schema_id, object_id):
        self._require_readable()
        require_structured_content_reference(brane_id, schema_id)
        existing = self._connection.execute(
            "SELECT o.size_bytes FROM structured_content_objects o "
            "JOIN structured_content_references r ON r.object_id=o.object_id "
            "WHERE r.brane_id=%s AND r.schema_id=%s AND r.object_id=%s",
            (brane_id, schema_id, object_id.value),
        ).fetchone()
        if existing is None:
            raise ObjectNotFoundError("Referenced structured content is unavailable.")
        return StoredObject(object_id, existing["size_bytes"])

    def remove_references(self, *, brane_id, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        require_structured_content_reference(brane_id, "deletion")
        self._connection.execute(
            "DELETE FROM structured_content_references WHERE brane_id=%s", (brane_id,)
        )
