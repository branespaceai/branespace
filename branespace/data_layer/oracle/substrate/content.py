"""Native CLOB custody for structured bodies; physical files never use this store."""

from threading import get_ident

from oracledb import DB_TYPE_CLOB

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    repository_write,
)
from branespace.data_layer.oracle.database.statements import _raw_json_text, execute, row
from branespace.kernel.domain.substrate.objects import (
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    StoredObject,
    require_content_batch,
    require_content_read_limit,
    require_content_set,
    require_structured_content_reference,
    structured_content_identity,
    structured_content_read_result,
    verified_structured_content,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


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
        return _bounded_body(result, max_bytes)


def _bounded_body(result, max_bytes):
    size, locator, units, small_text = result
    if type(size) is not int or size < 1:
        raise ObjectStoreIntegrityError("Structured content size is invalid.")
    if size > max_bytes:
        return size, None
    if type(units) is not int or not 0 <= units <= max_bytes:
        raise ObjectStoreIntegrityError("Structured content exceeds its declared size.")
    # CLOB lengths are characters. This bounds materialization even when
    # stored metadata is corrupt; the exact UTF-8 byte/hash check follows.
    text = small_text if units <= 1000 else locator.read(1, max_bytes)
    return size, text


def _publication_evidence(connection, brane_id, stored):
    with connection.cursor() as cursor:
        cursor.outputtypehandler = _clob_locator
        cursor.execute(
            "SELECT o.object_id,r.schema_id,o.size_bytes,"
            "CASE WHEN LENGTH(o.payload_text)>1000 THEN o.payload_text END,"
            "LENGTH(o.payload_text),DBMS_LOB.SUBSTR(o.payload_text,1000,1) "
            "FROM branes b LEFT JOIN structured_content_objects o ON o.object_id=:object_id "
            "LEFT JOIN structured_content_references r ON r.brane_id=b.id AND r.object_id=:object_id "
            "WHERE b.id=:brane_id",
            {"brane_id": brane_id, "object_id": stored.object_id.value},
            fetch_lobs=True,
        )
        record = cursor.fetchone()
        if record is None:
            raise ObjectNotFoundError("Structured content parent is unavailable.")
        return record[1], None if record[0] is None else _bounded_body(
            record[2:], stored.size_bytes
        )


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
            existing_schema, existing = _publication_evidence(self._connection, brane_id, stored)
            if existing is None:
                execute(
                    self._connection,
                    "INSERT INTO structured_content_objects (object_id,size_bytes,payload_text) "
                    "VALUES (:identity,:size_bytes,:body)",
                    {
                        "identity": stored.object_id.value,
                        "size_bytes": stored.size_bytes,
                        "body": text,
                    },
                    clob_parameters=("body",),
                )
            elif verified_structured_content(stored.object_id, *existing) != content:
                raise ObjectStoreIntegrityError("Structured content identity conflicts.")
            if existing_schema is None:
                execute(
                    self._connection,
                    "INSERT INTO structured_content_references (brane_id,object_id,schema_id) VALUES (:1,:2,:3)",
                    (brane_id, stored.object_id.value, schema_id),
                )
            elif existing_schema != schema_id:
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
        existing = _read_body(
            self._connection,
            "SELECT o.size_bytes,CASE WHEN LENGTH(o.payload_text)>1000 THEN o.payload_text END,"
            "LENGTH(o.payload_text),DBMS_LOB.SUBSTR(o.payload_text,1000,1) FROM structured_content_objects o "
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

    def read_set(self, requests, *, max_bytes):
        if getattr(self.read_batch, "__func__", None) is not _BATCH_READ:
            return None
        return self._read_batch(requests, max_bytes=max_bytes, eager=True)

    def read_batch(self, requests, *, max_bytes):
        return self._read_batch(requests, max_bytes=max_bytes, eager=False)

    def _read_batch(self, requests, *, max_bytes, eager):
        if (
            type(self) is not OracleStructuredContentStore
            or getattr(self.read, "__func__", None) is not _SCALAR_READ
            or getattr(self.read, "__self__", None) is not self
        ):
            return None
        (require_content_set if eager else require_content_batch)(requests, max_bytes)
        self._require_readable()
        transactions, connection, readable = (
            self._transactions,
            self._connection,
            self._require_readable,
        )
        token, phase, thread = transactions._read_token, transactions._storage_phase, get_ident()
        scope = transactions._scope
        if not eager and (
            scope is not None
            or token is None
            and phase is None
            or phase is not None
            and (type(phase) is not StorageObservationPhase or phase.scope is not None)
        ):
            return None
        if not requests:
            return () if eager else iter(())
        selected = " UNION ALL ".join(
            f"SELECT {index} AS ordinal,:{index * 3 + 1} AS brane_id,"
            f":{index * 3 + 2} AS schema_id,:{index * 3 + 3} AS object_id FROM dual"
            for index in range(len(requests))
        )
        values = tuple(
            value
            for request in requests
            for value in (
                request.brane_id,
                request.schema_id,
                request.object_id.value,
            )
        )
        outcomes = []
        with connection.cursor() as cursor:
            cursor.outputtypehandler = _raw_json_text if eager else _clob_locator
            payload_column = (
                f"CASE WHEN o.size_bytes<={max_bytes} AND LENGTH(o.payload_text)<={max_bytes} "
                "THEN o.payload_text END,"
                if eager
                else "CASE WHEN LENGTH(o.payload_text)>1000 THEN o.payload_text END,"
            )
            cursor.execute(
                "WITH requested AS ("
                + selected
                + ") SELECT q.ordinal,o.object_id,o.size_bytes,"
                + payload_column
                + "LENGTH(o.payload_text),DBMS_LOB.SUBSTR(o.payload_text,1000,1) "
                "FROM requested q LEFT JOIN structured_content_references r "
                "ON r.brane_id=q.brane_id AND r.schema_id=q.schema_id AND r.object_id=q.object_id "
                "LEFT JOIN structured_content_objects o ON o.object_id=r.object_id ORDER BY q.ordinal",
                values,
                fetch_lobs=not eager,
            )
            records = cursor.fetchall()
            if len(records) != len(requests) or any(
                row[0] != index for index, row in enumerate(records)
            ):
                raise ObjectStoreIntegrityError(
                    "Structured content batch differs from its selectors."
                )
            for request, (_, identity, size, locator, units, small_text) in zip(
                requests, records, strict=True
            ):
                text = None
                # Oracle CLOB LENGTH and locator.read amounts both use UCS-2
                # units. Prove the entire body fits, including trailing spaces.
                complete = type(units) is int and 0 <= units <= max_bytes
                if (
                    complete
                    and identity is not None
                    and type(size) is int
                    and 1 <= size <= max_bytes
                ):
                    # Keep locators bounded even when stored size metadata is corrupt.
                    # Up to 1000 UCS-2 units fit Oracle's 4000-byte SQL scalar.
                    # Ordinary short messages arrive with the set query instead
                    # of one extra CLOB round trip per selected source.
                    text = (
                        locator
                        if eager
                        else small_text
                        if units <= 1000
                        else locator.read(1, max_bytes)
                    )
                outcomes.append(
                    structured_content_read_result(
                        request,
                        found=identity is not None,
                        size_bytes=size,
                        text=text,
                        max_bytes=max_bytes,
                        complete=complete,
                    )
                )

        if eager:
            # This fixed acquisition contains no caller callback. Return detached
            # facts only after the original coherent reader/writer is confirmed.
            if (
                self._transactions is not transactions
                or self._connection is not connection
                or transactions._read_token is not token
                or transactions._storage_phase is not phase
                or transactions._scope is not scope
                or get_ident() != thread
            ):
                raise TransactionScopeError("Structured content set lost its original owner.")
            readable()
            return tuple(outcomes)

        def consume():
            for index in range(len(outcomes)):
                if (
                    self._transactions is not transactions
                    or self._connection is not connection
                    or self._require_readable is not readable
                    or transactions._connection is not connection
                    or transactions._read_token is not token
                    or transactions._storage_phase is not phase
                    or transactions._scope is not None
                    or get_ident() != thread
                ):
                    raise TransactionScopeError(
                        "Structured content batch lost its original snapshot."
                    )
                readable()
                outcome, outcomes[index] = outcomes[index], None
                yield outcome

        return consume()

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


_SCALAR_READ = OracleStructuredContentStore.read

_BATCH_READ = OracleStructuredContentStore.read_batch


_PROMPT_CONTENT_IMPLEMENTATIONS = capture_command_implementations(globals())
