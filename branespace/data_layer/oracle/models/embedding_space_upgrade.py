"""Offline upgrade of legacy Oracle conversation indexes under exclusive storage maintenance."""

from branespace.data_layer.oracle.database.catalog import read_native_objects
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.models.embedding_space_setup import configure_space
from branespace.data_layer.oracle.models.embedding_spaces import table_name
from branespace.data_layer.oracle.models.native_vector_indexes import (
    hnsw_resource_configuration_ready,
)
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_CAPABILITY,
    admitted_index_version,
)
from branespace.data_layer.oracle.models.native_vector_values import from_native
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.data_layer.relevance.vectors.records import space_from_row
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def upgrade_message_spaces(connection, runtime_user, require_custody):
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
