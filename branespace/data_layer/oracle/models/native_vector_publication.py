"""Publish the derived native layout in the same writer as its referenced vectors."""

from branespace.data_layer.oracle.database.statements import row, rows
from branespace.data_layer.oracle.models.native_vector_values import from_native
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError


def binding(connection, job_id):
    return row(
        connection,
        "SELECT b.scope_digest,b.slot,b.serving_revision,s.current_job_id,s.ready,"
        "s.serving_revision AS current_revision,s.lineage_id,s.applied_epoch,o.origin_job_id "
        "FROM relevance_native_vector_bindings b "
        "JOIN relevance_native_vector_slot_state s ON s.scope_digest=b.scope_digest AND s.slot=b.slot "
        "JOIN relevance_native_vector_slots o ON o.scope_digest=b.scope_digest AND o.slot=b.slot "
        "WHERE b.job_id=:job",
        {"job": job_id},
    )


def retain_artifacts(connection, artifacts, *, record, vector_space, vectors, native_table=None):
    """Retain only this bounded output batch, then stage every exact operation key."""
    from oracledb import DB_TYPE_BLOB

    from branespace.data_layer.common.relevance.vectors.artifact_values import (
        VectorArtifact,
        artifact_value,
        require_operation_outputs,
    )

    generation = artifacts.ensure(record)
    values = tuple(
        artifact_value(record, vector_space, value, scope_digest=generation["scope_digest"])
        for value in vectors
    )
    if (
        not values
        or len(values) > 64
        or len({value.artifact_digest for value in values}) != len(values)
    ):
        raise MessageVectorStorageError("Vector artifact batch is invalid.")
    key_markers = ",".join(f"(:{2 + i * 2},:{3 + i * 2})" for i in range(len(values)))
    private = rows(
        connection,
        "SELECT source_id,facet_digest,artifact_digest,operation_id FROM relevance_vector_changes "
        "WHERE job_id=:1 AND (source_id,facet_digest) IN (" + key_markers + ")",
        (
            record.job_id,
            *(key for value in values for key in (value.source_id, value.facet_digest)),
        ),
    )
    require_operation_outputs(record, values, private)
    fields = tuple(VectorArtifact.__dataclass_fields__)[:-2]
    markers = ",".join(":" + str(i + 1) for i in range(len(values)))
    coordinates = tuple(value.artifact_digest for value in values)
    payload_column = "p.vector_data" if native_table is None else "n.vector_data"
    native_join = (
        ""
        if native_table is None
        else f' LEFT JOIN "{native_table}" n ON n.artifact_digest=p.artifact_digest '
    )
    existing = {
        item["artifact_digest"]: item
        for item in rows(
            connection,
            f"SELECT a.*,p.artifact_digest AS payload_id,{payload_column} AS vector_data "
            "FROM relevance_vector_artifacts a "
            f"LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest {native_join}"
            "WHERE a.artifact_digest IN (" + markers + ")",
            coordinates,
        )
    }
    terms = {}
    for item in rows(
        connection,
        "SELECT artifact_digest,token,term_count FROM relevance_artifact_terms WHERE artifact_digest IN ("
        + markers
        + ") ORDER BY artifact_digest,token FETCH FIRST 65537 ROWS ONLY",
        coordinates,
    ):
        terms.setdefault(item["artifact_digest"], []).append((item["token"], item["term_count"]))
    headers, payloads = [], []
    for value in values:
        current = existing.get(value.artifact_digest)
        if current is None:
            headers.append(value)
            payloads.append(value)
        elif tuple(current[field] for field in fields) != value.metadata:
            raise MessageVectorStorageError("Immutable vector artifact metadata differs.")
        elif current["payload_id"] is None:
            if terms.get(value.artifact_digest):
                raise MessageVectorStorageError("Erased vector payload retained lexical data.")
            # This is a fresh, authorized APPLY with exact current source facts.
            # Read-only access never reconstructs a missing payload.
            payloads.append(value)
        elif (
            current["vector_data"] is None
            or (from_native(current["vector_data"]) if native_table else current["vector_data"])
            != value.vector_data
            or tuple(terms.get(value.artifact_digest, ())) != value.lexical_terms
        ):
            raise MessageVectorStorageError("Immutable vector artifact differs.")
    if headers:
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO relevance_vector_artifacts VALUES (:1,:2,:3,:4,:5,:6,:7,:8,:9)",
                [value.metadata for value in headers],
            )
    if payloads:
        payload_rows = []
        for value in payloads:
            data = None if native_table else value.vector_data
            if data is not None and len(data) > 32_767:
                # The thin driver's array DML can lose the session when binding
                # an inline 32 KiB BLOB. A locator carries the same exact bytes.
                data = connection.createlob(DB_TYPE_BLOB, data)
            payload_rows.append(
                (value.artifact_digest, value.version_id, value.content_object_id, data)
            )
        with connection.cursor() as cursor:
            cursor.setinputsizes(None, None, None, DB_TYPE_BLOB)
            cursor.executemany(
                "INSERT INTO relevance_vector_payloads VALUES (:1,:2,:3,:4)",
                payload_rows,
            )
        if native_table:
            from branespace.data_layer.oracle.models.embedding_spaces import insert_vectors

            insert_vectors(
                connection,
                vector_space,
                tuple((v.artifact_digest, v.version_id, v.vector_data) for v in payloads),
            )
        lexical = [
            (value.artifact_digest, token, count)
            for value in payloads
            for token, count in value.lexical_terms
        ]
        if lexical:
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO relevance_artifact_terms VALUES (:1,:2,:3)", lexical
                )
    artifacts.stage(
        record,
        tuple((value.source_id, value.facet_digest, value.artifact_digest) for value in values),
    )
    return values
