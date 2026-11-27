"""Explicit owner operations for conversation embedding spaces. Never called by a projection worker."""

from branespace.data_layer.common.relevance.vectors.records import space_from_row
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.models.embedding_spaces import (
    create_table_sql,
    definition,
    insert_vectors,
    table_name,
)
from branespace.data_layer.oracle.models.native_vector_catalog import (
    inspect_definition,
    inspect_table_grants,
)
from branespace.data_layer.oracle.models.native_vector_indexes import (
    create_hnsw_index_sql,
    hnsw_resource_configuration_ready,
    inspect_hnsw_index,
    require_hnsw_resource_configuration,
)
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_CAPABILITY,
    admitted_index_version,
)
from branespace.data_layer.oracle.models.native_vector_values import from_native
from branespace.data_layer.oracle.models.projection_generations import OracleVectorArtifacts
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutOutcomeUnknown


def inspect_space(connection, space, runtime_user, *, captured_grant=None):
    table = table_name(space)
    present = inspect_definition(
        connection,
        **definition(space),
        vector_index_name=table + "_A",
        inspect_vector_index=lambda: inspect_hnsw_index(connection, table),
    )
    granted = (
        inspect_table_grants(connection, table, runtime_user, privileges=("SELECT", "INSERT"))
        if captured_grant is None
        else captured_grant
    )
    indexed = present and inspect_hnsw_index(connection, table)
    return present, granted, indexed


def setup_facts(space, runtime_user):
    return dict(space_digest=space.digest, table_name=table_name(space), runtime_user=runtime_user)


def check_event(events, event_id, step, facts):
    event = events.get_event(event_id)
    if (
        event is None
        or event.event_type != f"kernel.storage.message_embedding_space.{step}.v1"
        or event.source != "kernel.storage.message_embedding_space"
        or event.actor_id != "local.node.operator"
        or dict(event.payload) != facts
    ):
        raise CoreStorageUnavailable("Conversation embedding configuration evidence differs.")


def configure_space(connection, space, runtime_user, require_custody):
    table = table_name(space)
    if not admitted_index_version(connection.version):
        raise CoreStorageUnavailable(
            "This Oracle version cannot maintain the conversation vector index."
        )
    require_custody()
    transactions = OracleUnitOfWork(connection)
    events = OracleEventStore(connection, transactions)
    facts = setup_facts(space, runtime_user)

    def append(step):
        return events.append(
            event_type=f"kernel.storage.message_embedding_space.{step}.v1",
            actor_id="local.node.operator",
            source="kernel.storage.message_embedding_space",
            payload=facts,
        ).id

    with transactions.transaction():
        saved = row(
            connection,
            "SELECT * FROM message_embedding_spaces WHERE space_digest=:1",
            (space.digest,),
        )
        if saved is None:
            if row(
                connection,
                "SELECT 1 AS n FROM user_objects WHERE object_name IN (:1,:2)",
                (table, table + "_A"),
            ):
                raise CoreStorageUnavailable(
                    "The conversation embedding table name is already in use."
                )
            require_hnsw_resource_configuration(connection)
            OracleVectorArtifacts(connection).retain_space(space)
            execute(
                connection,
                "INSERT INTO message_embedding_spaces(space_digest,table_name,runtime_user,setup_event_id) "
                "VALUES (:1,:2,:3,:4)",
                (space.digest, table, runtime_user, append("requested")),
            )
        else:
            if any(saved[k] != v for k, v in facts.items()):
                raise CoreStorageUnavailable("Conversation embedding configuration conflicts.")
            check_event(events, saved["setup_event_id"], "requested", facts)
            if saved["ready_event_id"]:
                check_event(events, saved["ready_event_id"], "ready", facts)
    present, granted, indexed = inspect_space(connection, space, runtime_user)
    if saved and saved["ready_event_id"]:
        if not (present and granted and indexed):
            raise CoreStorageUnavailable("A previously configured conversation index has changed.")
        return
    phase = saved["setup_phase"] if saved else "requested"
    steps = (
        ("requested", "creating_table", "table_created", present, create_table_sql(space)),
        (
            "table_created",
            "granting",
            "granted",
            granted,
            f'GRANT SELECT,INSERT ON "{table}" TO "{runtime_user}"',
        ),
        ("granted", "creating_index", "indexed", indexed, create_hnsw_index_sql(table)),
    )
    for previous, entered, completed, observed, statement in steps:
        if phase not in (previous, entered):
            continue
        if phase == previous:
            if observed:
                raise CoreStorageUnavailable(
                    "Conversation index setup found an object without its creation intent."
                )
            require_custody()
            if entered == "creating_index":
                require_hnsw_resource_configuration(connection)
            with transactions.transaction():
                execute(
                    connection,
                    "UPDATE message_embedding_spaces SET setup_phase=:1 WHERE space_digest=:2",
                    (entered, space.digest),
                )
            execute(connection, statement)
        elif not observed:
            raise NativeVectorLayoutOutcomeUnknown(
                "An earlier conversation index setup step remains unconfirmed."
            )
        require_custody()
        with transactions.transaction():
            execute(
                connection,
                "UPDATE message_embedding_spaces SET setup_phase=:1 WHERE space_digest=:2",
                (completed, space.digest),
            )
        phase = completed
    if inspect_space(connection, space, runtime_user) != (True, True, True):
        raise CoreStorageUnavailable("Conversation embedding setup could not be verified.")
    with transactions.transaction():
        require_custody()
        row(
            connection,
            "SELECT space_digest FROM relevance_vector_spaces WHERE space_digest=:1 FOR UPDATE",
            (space.digest,),
        )
        copy_retained_vectors(connection, space)
        execute(
            connection,
            "UPDATE message_embedding_spaces SET ready_event_id=:1,setup_phase='ready' "
            "WHERE space_digest=:2 AND ready_event_id IS NULL",
            (append("ready"), space.digest),
        )


def copy_retained_vectors(connection, space):
    """Stream existing float32 payloads and verify native readback in the same transaction."""
    table = table_name(space)
    last = " "
    while batch := rows(
        connection,
        "SELECT a.artifact_digest,a.version_id,p.vector_data FROM relevance_vector_artifacts a "
        "JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest "
        "JOIN relevance_vector_facets f ON f.facet_digest=a.facet_digest "
        "WHERE a.space_digest=:1 AND a.source_kind='message' AND CAST(f.facet_id AS VARCHAR2(255 CHAR))='message.text' "
        "AND a.artifact_digest>:2 ORDER BY a.artifact_digest FETCH FIRST 64 ROWS ONLY",
        (space.digest, last),
    ):
        values = [(v["artifact_digest"], v["version_id"], v["vector_data"]) for v in batch]
        insert_vectors(connection, space, values)
        markers = ",".join(f":{i}" for i in range(1, len(values) + 1))
        copied = rows(
            connection,
            f'SELECT artifact_digest,message_id,vector_data FROM "{table}" '
            f"WHERE artifact_digest IN ({markers}) ORDER BY artifact_digest",
            tuple(v[0] for v in values),
        )
        if [
            (v["artifact_digest"], v["message_id"], from_native(v["vector_data"])) for v in copied
        ] != values:
            raise CoreStorageUnavailable("Conversation embedding byte verification failed.")
        execute(
            connection,
            f"UPDATE relevance_vector_payloads SET vector_data=NULL WHERE artifact_digest IN ({markers})",
            tuple(v[0] for v in values),
        )
        last = values[-1][0]


def upgrade_message_spaces(connection, runtime_user, require_custody):
    from branespace.data_layer.oracle.database.catalog import read_native_objects

    require_custody()
    objects, _ = read_native_objects(connection)
    old = [obj for obj in objects if obj["family"] == "message"]
    spaces = {}
    for obj in old:
        space = ModelEmbeddingVectorSpace.from_payload(obj["vector_space"])
        spaces[space.digest] = space
    if not old and not admitted_index_version(connection.version):
        return
    # Include empty generations and spaces whose original vectors predate native serving.
    for saved in rows(
        connection,
        "SELECT s.* FROM relevance_vector_spaces s WHERE EXISTS "
        "(SELECT 1 FROM relevance_vector_generations g JOIN relevance_host_projection_coordination h "
        "ON h.job_id=g.job_id WHERE g.space_digest=s.space_digest AND "
        "h.source_coordinate_key=projection_source_coordinate(:1,:2,:3)) OR EXISTS "
        "(SELECT 1 FROM relevance_vector_artifacts a WHERE a.space_digest=s.space_digest "
        "AND a.source_kind='message')",
        (MESSAGE_SOURCE_AUTHORITY_ID, MESSAGE_SOURCE_CORPUS_ID, MESSAGE_SOURCE_PLUGIN_ID),
    ):
        space = space_from_row(saved)
        if (
            type(space) is ModelEmbeddingVectorSpace
            and INDEX_CAPABILITY.supports(space)
            and (space.digest in spaces or hnsw_resource_configuration_ready(connection))
        ):
            spaces[space.digest] = space
    for space in spaces.values():
        configure_space(connection, space, runtime_user, require_custody)
    for obj in old:
        space = ModelEmbeddingVectorSpace.from_payload(obj["vector_space"])
        if obj["runtime_user"] != runtime_user:
            raise CoreStorageUnavailable(
                "The original conversation index belongs to another principal."
            )
        legacy, target = obj["table"], table_name(space)
        # Each source object and grant has already been reconciled against the owner's
        # old DDL journal. Verify its rows, including private in-flight work, before DROP.
        with OracleUnitOfWork(connection).transaction():
            require_custody()
            if obj["present"]:
                last = " "
                while batch := rows(
                    connection,
                    f"SELECT o.artifact_digest,o.message_id,o.vector_data AS old_data,n.message_id AS new_id,"
                    f'n.vector_data AS new_data FROM "{legacy}" o LEFT JOIN "{target}" n '
                    "ON n.artifact_digest=o.artifact_digest WHERE o.message_id>:1 "
                    "ORDER BY o.message_id FETCH FIRST 64 ROWS ONLY",
                    (last,),
                ):
                    if any(
                        v["new_id"] != v["message_id"]
                        or from_native(v["old_data"]) != from_native(v["new_data"])
                        for v in batch
                    ):
                        raise CoreStorageUnavailable(
                            "The original conversation vectors differ. The legacy table was retained."
                        )
                    last = batch[-1]["message_id"]
            marker = row(
                connection,
                "SELECT space_digest FROM message_embedding_slot_upgrades WHERE origin_job_id=:1",
                (obj["identity"],),
            )
            if marker is None:
                execute(
                    connection,
                    "INSERT INTO message_embedding_slot_upgrades VALUES (:1,:2)",
                    (obj["identity"], space.digest),
                )
            elif marker["space_digest"] != space.digest:
                raise CoreStorageUnavailable("The original conversation index upgrade conflicts.")
        if obj["present"]:
            require_custody()
            execute(connection, f'DROP TABLE "{legacy}" PURGE')
