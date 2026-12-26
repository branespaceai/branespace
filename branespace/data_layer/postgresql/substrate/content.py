"""Exact structured payloads in the selected PostgreSQL transaction, never JSONB reserialization."""

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.phase import (
    repository_write,
)
from branespace.data_layer.common.transactions.query_parts import content_batches
from branespace.data_layer.common.transactions.query_parts.content_batches import (
    read_content_batch,
    require_aligned_rows,
    selector_values,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    StoredObject,
    require_content_read_limit,
    require_structured_content_reference,
    structured_content_identity,
    structured_content_read_result,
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
            evidence = self._connection.execute(
                "SELECT o.object_id,o.size_bytes,SUBSTRING(o.payload_text,1,%(size)s) AS payload_text,"
                "r.schema_id FROM branes b "
                "LEFT JOIN structured_content_objects o ON o.object_id=%(object_id)s "
                "LEFT JOIN structured_content_references r ON r.brane_id=b.id AND r.object_id=%(object_id)s "
                "WHERE b.id=%(brane_id)s",
                {
                    "brane_id": brane_id,
                    "object_id": stored.object_id.value,
                    "size": stored.size_bytes,
                },
            ).fetchone()
            if evidence is None:
                raise ObjectNotFoundError("Structured content parent is unavailable.")
            if evidence["object_id"] is None:
                self._connection.execute(
                    "INSERT INTO structured_content_objects (object_id,size_bytes,payload_text) "
                    "VALUES (%s,%s,%s)",
                    (stored.object_id.value, stored.size_bytes, text),
                )
            elif (
                verified_structured_content(
                    stored.object_id, evidence["size_bytes"], evidence["payload_text"]
                )
                != content
            ):
                raise ObjectStoreIntegrityError("Structured content identity conflicts.")
            if evidence["schema_id"] is None:
                self._connection.execute(
                    "INSERT INTO structured_content_references (brane_id,object_id,schema_id) "
                    "VALUES (%s,%s,%s)",
                    (brane_id, stored.object_id.value, schema_id),
                )
            elif evidence["schema_id"] != schema_id:
                raise ObjectStoreIntegrityError("Structured content reference conflicts.")
            return stored

    def read(self, *, brane_id, schema_id, object_id, max_bytes):
        self._require_readable()
        require_structured_content_reference(brane_id, schema_id)
        require_content_read_limit(max_bytes)
        from branespace.data_layer.common.transactions.query_parts.message_rows import (
            observed_message,
        )

        acquired = observed_message(self, brane_id, schema_id, object_id, max_bytes)
        if acquired is not NotImplemented:
            return acquired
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

    def read_set(self, requests, *, max_bytes):
        if getattr(self.read_batch, "__func__", None) is not _BATCH_READ:
            return None
        return self._read_batch(requests, max_bytes=max_bytes, eager=True)

    def read_batch(self, requests, *, max_bytes):
        return self._read_batch(requests, max_bytes=max_bytes, eager=False)

    def _read_batch(self, requests, *, max_bytes, eager):
        if (
            type(self) is not PostgreSQLStructuredContentStore
            or getattr(self.read, "__func__", None) is not _SCALAR_READ
            or getattr(self.read, "__self__", None) is not self
        ):
            return None
        return read_content_batch(self, requests, max_bytes, eager=eager, acquire=_batch_outcomes)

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


def _batch_outcomes(connection, requests, max_bytes, *, eager):
    selected = ",".join(f"({index},%s,%s,%s)" for index in range(len(requests)))
    values = selector_values(requests) + (max_bytes, max_bytes, max_bytes)
    cursor = connection.execute(
        "WITH requested(ordinal,brane_id,schema_id,object_id) AS (VALUES " + selected + ") "
        "SELECT q.ordinal,o.object_id,o.size_bytes,"
        "CASE WHEN o.size_bytes<=%s THEN substring(o.payload_text,1,%s) END AS payload_text,"
        "char_length(o.payload_text)<=%s AS complete_body "
        "FROM requested q LEFT JOIN structured_content_references r "
        "ON r.brane_id=q.brane_id AND r.schema_id=q.schema_id AND r.object_id=q.object_id "
        "LEFT JOIN structured_content_objects o ON o.object_id=r.object_id ORDER BY q.ordinal",
        values,
    )
    try:
        records = cursor.fetchall()
    finally:
        cursor.close()
    require_aligned_rows(requests, records, "ordinal")
    outcomes = [
        structured_content_read_result(
            request,
            found=record["object_id"] is not None,
            size_bytes=record["size_bytes"],
            text=record["payload_text"],
            max_bytes=max_bytes,
            complete=record["complete_body"] is True,
        )
        for request, record in zip(requests, records, strict=True)
    ]
    records.clear()
    return outcomes


_SCALAR_READ = PostgreSQLStructuredContentStore.read

_BATCH_READ = PostgreSQLStructuredContentStore.read_batch


_PROMPT_CONTENT_IMPLEMENTATIONS = capture_command_implementations(globals(), vars(content_batches))
