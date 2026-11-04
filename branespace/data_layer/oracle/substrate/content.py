"""Native CLOB custody for structured bodies; physical files never use this store."""

from oracledb import DB_TYPE_CLOB

from branespace.data_layer.oracle.database.statements import execute, row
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


def _clob_locator(cursor, metadata):
    # JSON-marked CLOBs must remain bounded locators, never auto-decoded dicts.
    if metadata.type_code == DB_TYPE_CLOB:
        return cursor.var(DB_TYPE_CLOB, arraysize=cursor.arraysize)


def _read_body(connection, statement, parameters, max_bytes):
    with connection.cursor() as cursor:
        cursor.outputtypehandler = _clob_locator
        cursor.execute(statement, parameters, fetch_lobs=True)
        result = cursor.fetchone()
        if result is None:
            return None
        size, locator = result
        if type(size) is not int or size < 1:
            raise ObjectStoreIntegrityError("Structured content size is invalid.")
        if size > max_bytes:
            return size, None
        # CLOB lengths are characters. This bounds materialization even when
        # stored metadata is corrupt; the exact UTF-8 byte/hash check follows.
        text = locator.read(1, max_bytes)
        return size, text


class OracleStructuredContentStore:
    def __init__(self, connection, transactions, *, require_readable):
        self._connection = connection
        self._transactions = transactions
        self._require_readable = require_readable

    def publish(self, *, brane_id, schema_id, content, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        require_structured_content_reference(brane_id, schema_id)
        stored, text = structured_content_identity(content)
        with repository_write(self, scope):
            if row(self._connection, "SELECT 1 FROM branes WHERE id=:1", (brane_id,)) is None:
                raise ObjectNotFoundError("Structured content parent is unavailable.")
            existing = _read_body(
                self._connection,
                "SELECT size_bytes,payload_text FROM structured_content_objects WHERE object_id=:1",
                (stored.object_id.value,),
                stored.size_bytes,
            )
            if existing is None:
                execute(
                    self._connection,
                    "INSERT INTO structured_content_objects (object_id,size_bytes,payload_text) "
                    "VALUES (:identity,:size_bytes,:body)",
                    {"identity": stored.object_id.value, "size_bytes": stored.size_bytes, "body": text},
                    clob_parameters=("body",),
                )
            elif verified_structured_content(stored.object_id, *existing) != content:
                raise ObjectStoreIntegrityError("Structured content identity conflicts.")
            reference = row(
                self._connection,
                "SELECT schema_id FROM structured_content_references WHERE brane_id=:1 AND object_id=:2",
                (brane_id, stored.object_id.value),
            )
            if reference is None:
                execute(
                    self._connection,
                    "INSERT INTO structured_content_references (brane_id,object_id,schema_id) VALUES (:1,:2,:3)",
                    (brane_id, stored.object_id.value, schema_id),
                )
            elif reference["schema_id"] != schema_id:
                raise ObjectStoreIntegrityError("Structured content reference conflicts.")
            return stored

    def read(self, *, brane_id, schema_id, object_id, max_bytes):
        self._require_readable()
        require_structured_content_reference(brane_id, schema_id)
        require_content_read_limit(max_bytes)
        existing = _read_body(
            self._connection,
            "SELECT o.size_bytes,o.payload_text FROM structured_content_objects o "
            "JOIN structured_content_references r ON r.object_id=o.object_id "
            "WHERE r.brane_id=:1 AND r.schema_id=:2 AND r.object_id=:3",
            (brane_id, schema_id, object_id.value),
            max_bytes,
        )
        if existing is None:
            raise ObjectNotFoundError("Referenced structured content is unavailable.")
        if existing[0] > max_bytes:
            return None
        return verified_structured_content(object_id, *existing)

    def inspect_reference(self, *, brane_id, schema_id, object_id):
        self._require_readable()
        require_structured_content_reference(brane_id, schema_id)
        existing = row(
            self._connection,
            "SELECT o.size_bytes FROM structured_content_objects o "
            "JOIN structured_content_references r ON r.object_id=o.object_id "
            "WHERE r.brane_id=:1 AND r.schema_id=:2 AND r.object_id=:3",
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
            "DELETE FROM structured_content_references WHERE brane_id=:1",
            (brane_id,),
        )
