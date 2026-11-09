"""Publish the derived native layout in the same writer as its referenced vectors."""

from branespace.data_layer.oracle.database.locks import _call, _lock_id
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.models.native_vector_journal import LayoutJournal
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
    layout_name,
)
from branespace.data_layer.oracle.models.native_vector_values import from_native
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutRequest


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


def slot_binding(connection, record):
    from branespace.data_layer.oracle.models.projection_generations import OracleVectorArtifacts

    value = binding(connection, record.job_id)
    if (
        value is None
        or value["scope_digest"] != OracleVectorArtifacts(connection).coordinates(record)[0]
        or value["slot"] not in (0, 1)
        or value["serving_revision"] < 1
        or value["current_job_id"] != record.job_id
        or value["serving_revision"] != value["current_revision"]
        or row(
            connection,
            "SELECT 1 FROM relevance_projection_retirements WHERE job_id=:job",
            {"job": record.job_id},
        )
        is not None
    ):
        raise MessageVectorStorageError("Exact native serving binding is unavailable.")
    return value


def lock_private_slot(connection, record):
    selected = slot_binding(connection, record)
    namespace = row(connection, "SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS name FROM dual")[
        "name"
    ]
    key = _lock_id(
        namespace, "vector-slot:" + selected["scope_digest"] + ":" + str(selected["slot"])
    )
    with connection.cursor() as cursor:
        result = cursor.var(int)
        cursor.execute(
            "BEGIN :result := SYS.DBMS_LOCK.REQUEST(id=>:key,lockmode=>6,"
            "timeout=>0,release_on_commit=>TRUE); END;",
            result=result,
            key=key,
        )
        status = result.getvalue()
    # Repeated bounded batches can already hold this transaction's exclusive
    # lock. CONVERT proves custody; it cannot reacquire a missing lock.
    if status not in (0, 4) or (status == 4 and _call(connection, "convert", key, 6) != 0):
        raise MessageVectorStorageError("Native serving slot is in use.")
    if slot_binding(connection, record) != selected:
        raise MessageVectorStorageError("Native serving binding changed.")
    return selected


def promote_slot(connection, record):
    if record.ranking_descriptor.index_kind_id != INDEX_KIND:
        return
    selected = lock_private_slot(connection, record)
    if selected["ready"] != 1:
        raise MessageVectorStorageError("Native serving successor is not ready.")
    changed = execute(
        connection,
        "UPDATE relevance_native_vector_slot_state SET applied_epoch=:epoch "
        "WHERE scope_digest=:scope AND slot=:slot AND current_job_id=:job AND serving_revision=:revision",
        {
            "epoch": record.authorization.target_generation.generation,
            "scope": selected["scope_digest"],
            "slot": selected["slot"],
            "job": record.job_id,
            "revision": selected["serving_revision"],
        },
    )
    if changed != 1:
        raise MessageVectorStorageError("Native serving promotion lost its binding.")


def publish_layout(connection, transactions, *, record, vector_space, artifacts):
    """Only bounded private-slot DML; canonical artifact bytes remain untouched."""
    from oracledb import DB_TYPE_VECTOR

    from branespace.data_layer.oracle.models.native_vector_values import to_native

    if record.ranking_descriptor.index_kind_id != INDEX_KIND:
        return
    transactions.require_writable(connection)
    if record.ranking_descriptor.index_kind_digest != INDEX_DIGEST:
        raise MessageVectorStorageError("Native vector index recipe differs.")
    binding = lock_private_slot(connection, record)
    if binding["ready"]:
        raise MessageVectorStorageError("Ready serving slot cannot accept publication.")
    prepared_journal(connection, transactions, record, vector_space, binding=binding)
    table = layout_name(binding["origin_job_id"])
    parameters = {
        "scope": binding["scope_digest"],
        **{f"m{i}": v.source_id for i, v in enumerate(artifacts)},
    }
    markers = ",".join(":m" + str(i) for i in range(len(artifacts)))
    existing = {
        item["message_id"]: item
        for item in rows(
            connection,
            f'SELECT message_id,artifact_digest,vector_data FROM "{table}" '
            f"WHERE scope_digest=:scope AND message_id IN ({markers})",
            parameters,
        )
    }
    changed = []
    for value in artifacts:
        previous = existing.get(value.source_id)
        if previous is None or previous["artifact_digest"] != value.artifact_digest:
            changed.append(value)
        elif from_native(previous["vector_data"]) != value.vector_data:
            raise MessageVectorStorageError("Native vector layout content conflicts.")
    if not changed:
        return
    parameters = {
        "scope": binding["scope_digest"],
        **{f"m{i}": v.source_id for i, v in enumerate(changed)},
    }
    markers = ",".join(":m" + str(i) for i in range(len(changed)))
    execute(
        connection,
        f'DELETE FROM "{table}" WHERE scope_digest=:scope AND message_id IN ({markers})',
        parameters,
    )
    with connection.cursor() as cursor:
        cursor.setinputsizes(None, None, None, DB_TYPE_VECTOR)
        cursor.executemany(
            f'INSERT INTO "{table}"(scope_digest,message_id,artifact_digest,vector_data) VALUES (:1,:2,:3,:4)',
            [
                (
                    binding["scope_digest"],
                    value.source_id,
                    value.artifact_digest,
                    to_native(value.vector_data),
                )
                for value in changed
            ],
        )


def remove_sources(connection, transactions, *, record, changes):
    if record.ranking_descriptor.index_kind_id != INDEX_KIND:
        return
    transactions.require_writable(connection)
    binding = lock_private_slot(connection, record)
    if binding["ready"]:
        raise MessageVectorStorageError("Ready serving slot cannot accept removals.")
    text_facets = {
        item.facet_declaration_digest
        for item in record.facet_set.declarations
        if item.facet_id == "message.text"
    }
    selected = tuple(
        source for source, facet, artifact in changes if facet in text_facets and artifact is None
    )
    if not selected:
        return
    markers = ",".join(":" + str(i + 2) for i in range(len(selected)))
    execute(
        connection,
        f'DELETE FROM "{layout_name(binding["origin_job_id"])}" '
        "WHERE scope_digest=:1 AND message_id IN (" + markers + ")",
        (binding["scope_digest"], *selected),
    )


def prepared_journal(connection, transactions, record, vector_space, *, binding):
    origin = binding["origin_job_id"]
    retained = row(
        connection,
        "SELECT intent_event_id FROM relevance_native_vector_steps WHERE job_id=:job AND step='table'",
        {"job": origin},
    )
    event = (
        None
        if retained is None
        else OracleEventStore(connection, transactions).get_event(retained["intent_event_id"])
    )
    if event is None:
        raise MessageVectorStorageError("Native vector layout is not prepared.")
    facts = {
        key: value for key, value in event.payload.items() if key not in {"request_digest", "step"}
    }
    if (
        facts.get("job_id") != origin
        or facts.get("vector_space") != vector_space.payload
        or facts.get("scope_digest") != binding["scope_digest"]
        or facts.get("slot") != binding["slot"]
    ):
        raise MessageVectorStorageError("Native vector preparation differs from publication.")
    request = NativeVectorLayoutRequest(
        origin, facts["authorization_digest"], record.acquisition_generation, vector_space
    )
    journal = LayoutJournal(connection, transactions, request, facts)
    if any(
        value is None or value["completion_event_id"] is None
        for value in (journal.read("table"), journal.read("grant"))
    ):
        raise MessageVectorStorageError("Native vector preparation has not settled.")
    return journal


def retain_artifacts(connection, artifacts, *, record, vector_space, vectors):
    """Retain only this bounded output batch, then stage every exact operation key."""
    from oracledb import DB_TYPE_BLOB

    from branespace.data_layer.relevance.vectors.artifact_values import (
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
    existing = {
        item["artifact_digest"]: item
        for item in rows(
            connection,
            "SELECT a.*,p.vector_data FROM relevance_vector_artifacts a LEFT JOIN relevance_vector_payloads p "
            "ON p.artifact_digest=a.artifact_digest WHERE a.artifact_digest IN (" + markers + ")",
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
        elif current["vector_data"] is None:
            if terms.get(value.artifact_digest):
                raise MessageVectorStorageError("Erased vector payload retained lexical data.")
            # This is a fresh, authorized APPLY with exact current source facts.
            # Read-only access never reconstructs a missing payload.
            payloads.append(value)
        elif (
            current["vector_data"] != value.vector_data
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
        with connection.cursor() as cursor:
            cursor.setinputsizes(None, None, None, DB_TYPE_BLOB)
            cursor.executemany(
                "INSERT INTO relevance_vector_payloads VALUES (:1,:2,:3,:4)",
                [
                    (
                        value.artifact_digest,
                        value.version_id,
                        value.content_object_id,
                        value.vector_data,
                    )
                    for value in payloads
                ],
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
