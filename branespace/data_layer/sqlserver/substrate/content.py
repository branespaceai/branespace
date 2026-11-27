"""Native selected-database custody of exact structured content."""

from threading import get_ident

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    repository_write,
)
from branespace.data_layer.sqlserver.database.statements import execute, row, rows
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
            evidence = row(
                self._connection,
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
            )
            if evidence is None:
                raise ObjectNotFoundError("Structured content parent is unavailable.")
            if evidence["object_id"] is None:
                execute(
                    self._connection,
                    "INSERT INTO structured_content_objects (object_id,size_bytes,payload_text) "
                    "VALUES (%(1)s,%(2)s,%(3)s)",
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
                execute(
                    self._connection,
                    "INSERT INTO structured_content_references (brane_id,object_id,schema_id) "
                    "VALUES (%(1)s,%(2)s,%(3)s)",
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

    def read_set(self, requests, *, max_bytes):
        if getattr(self.read_batch, "__func__", None) is not _BATCH_READ:
            return None
        return self._read_batch(requests, max_bytes=max_bytes, eager=True)

    def read_batch(self, requests, *, max_bytes):
        return self._read_batch(requests, max_bytes=max_bytes, eager=False)

    def _read_batch(self, requests, *, max_bytes, eager):
        if (
            type(self) is not SQLServerStructuredContentStore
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
            f"SELECT {index} AS ordinal,"
            + ",".join(
                f"CAST(%({index * 3 + offset})s AS NVARCHAR({width})) COLLATE Latin1_General_100_BIN2_UTF8 AS {name}"
                # Selectors allow 512 Unicode characters: do not truncate 1024
                # UTF-16 units into a different existing parent or schema key.
                for offset, (name, width) in enumerate(
                    (("brane_id", 1024), ("schema_id", 1024), ("object_id", 64)), 1
                )
            )
            for index in range(len(requests))
        )
        bound = len(requests) * 3 + 1
        values = tuple(
            value
            for request in requests
            for value in (
                request.brane_id,
                request.schema_id,
                request.object_id.value,
            )
        ) + (max_bytes,)
        records = rows(
            connection,
            "WITH requested AS (" + selected + ") SELECT q.ordinal,o.object_id,o.size_bytes,"
            f"CASE WHEN o.size_bytes<=%({bound})s THEN SUBSTRING(o.payload_text,1,%({bound})s) END AS payload_text,"
            f"CASE WHEN DATALENGTH(o.payload_text)=DATALENGTH(SUBSTRING(o.payload_text,1,%({bound})s)) "
            "THEN 1 ELSE 0 END AS complete_body "
            "FROM requested q LEFT JOIN structured_content_references r "
            "ON r.brane_id=q.brane_id AND r.schema_id=q.schema_id AND r.object_id=q.object_id "
            "LEFT JOIN structured_content_objects o ON o.object_id=r.object_id ORDER BY q.ordinal",
            values,
        )
        if len(records) != len(requests) or any(
            row["ordinal"] != index for index, row in enumerate(records)
        ):
            raise ObjectStoreIntegrityError("Structured content batch differs from its selectors.")
        outcomes = [
            structured_content_read_result(
                request,
                found=record["object_id"] is not None,
                size_bytes=record["size_bytes"],
                text=record["payload_text"],
                max_bytes=max_bytes,
                complete=record["complete_body"] == 1,
            )
            for request, record in zip(requests, records, strict=True)
        ]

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


_SCALAR_READ = SQLServerStructuredContentStore.read

_BATCH_READ = SQLServerStructuredContentStore.read_batch


_PROMPT_CONTENT_IMPLEMENTATIONS = capture_command_implementations(globals())
