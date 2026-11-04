"""Native selected-database custody of exact structured content."""

from branespace.data_layer.sqlserver.database.statements import execute, row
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


class SQLServerStructuredContentStore:
    def __init__(self, connection, transactions, *, require_readable):
        self._connection = connection
        self._transactions = transactions
        self._require_readable = require_readable

    def publish(self, *, brane_id, schema_id, content, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        require_structured_content_reference(brane_id, schema_id)
        stored, text = structured_content_identity(content)
        with repository_write(self, scope):
            if row(self._connection, "SELECT 1 FROM branes WHERE id=%(1)s", (brane_id,)) is None:
                raise ObjectNotFoundError("Structured content parent is unavailable.")
            existing = row(
                self._connection,
                "SELECT size_bytes,SUBSTRING(payload_text,1,%(1)s) AS payload_text "
                "FROM structured_content_objects WHERE object_id=%(2)s",
                (stored.size_bytes, stored.object_id.value),
            )
            if existing is None:
                execute(
                    self._connection,
                    "INSERT INTO structured_content_objects (object_id,size_bytes,payload_text) "
                    "VALUES (%(1)s,%(2)s,%(3)s)",
                    (stored.object_id.value, stored.size_bytes, text),
                )
            elif (
                verified_structured_content(
                    stored.object_id, existing["size_bytes"], existing["payload_text"]
                )
                != content
            ):
                raise ObjectStoreIntegrityError("Structured content identity conflicts.")
            reference = row(
                self._connection,
                "SELECT schema_id FROM structured_content_references WHERE brane_id=%(1)s AND object_id=%(2)s",
                (brane_id, stored.object_id.value),
            )
            if reference is None:
                execute(
                    self._connection,
                    "INSERT INTO structured_content_references (brane_id,object_id,schema_id) "
                    "VALUES (%(1)s,%(2)s,%(3)s)",
                    (brane_id, stored.object_id.value, schema_id),
                )
            elif reference["schema_id"] != schema_id:
                raise ObjectStoreIntegrityError("Structured content reference conflicts.")
            return stored

    def read(self, *, brane_id, schema_id, object_id, max_bytes):
        self._require_readable()
        require_structured_content_reference(brane_id, schema_id)
        require_content_read_limit(max_bytes)
        existing = row(
            self._connection,
            "SELECT o.size_bytes,CASE WHEN o.size_bytes<=%(1)s "
            "THEN SUBSTRING(o.payload_text,1,%(2)s) END AS payload_text "
            "FROM structured_content_objects o JOIN structured_content_references r "
            "ON r.object_id=o.object_id WHERE r.brane_id=%(3)s AND r.schema_id=%(4)s AND r.object_id=%(5)s",
            (max_bytes, max_bytes, brane_id, schema_id, object_id.value),
        )
        if existing is None:
            raise ObjectNotFoundError("Referenced structured content is unavailable.")
        if existing["size_bytes"] > max_bytes:
            return None
        return verified_structured_content(
            object_id, existing["size_bytes"], existing["payload_text"]
        )

    def inspect_reference(self, *, brane_id, schema_id, object_id):
        self._require_readable()
        require_structured_content_reference(brane_id, schema_id)
        existing = row(
            self._connection,
            "SELECT o.size_bytes FROM structured_content_objects o "
            "JOIN structured_content_references r ON r.object_id=o.object_id "
            "WHERE r.brane_id=%(1)s AND r.schema_id=%(2)s AND r.object_id=%(3)s",
            (brane_id, schema_id, object_id.value),
        )
        if existing is None:
            raise ObjectNotFoundError("Referenced structured content is unavailable.")
        return StoredObject(object_id, existing["size_bytes"])

    def remove_references(self, *, brane_id, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        require_structured_content_reference(brane_id, "deletion")
        execute(
            self._connection,
            "DELETE FROM structured_content_references WHERE brane_id=%(1)s",
            (brane_id,),
        )
