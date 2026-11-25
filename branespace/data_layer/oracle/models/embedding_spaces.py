"""One fixed-dimension Oracle HNSW table per configured conversation embedding space."""

import re

from oracledb import DB_TYPE_VECTOR

from branespace.data_layer.oracle.database.statements import row, rows
from branespace.data_layer.oracle.models.native_vector_layout import INDEX_CAPABILITY
from branespace.data_layer.oracle.models.native_vector_values import from_native, to_native
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable


def table_name(space):
    if type(space) is not ModelEmbeddingVectorSpace or not INDEX_CAPABILITY.supports(space):
        raise NativeVectorLayoutUnavailable("Unsupported Oracle conversation embedding space.")
    model = re.sub(r"[^A-Z0-9]+", "_", space.payload["model_id"].upper()).strip("_")[:36]
    return f"MESSAGE_EMBEDDINGS_{model or 'MODEL'}_{space.dimensions}_{space.digest[7:23].upper()}"


def definition(space):
    return dict(
        table=table_name(space),
        columns=(
            ("SPACE_DIGEST", "VARCHAR2", 71),
            ("MESSAGE_ID", "VARCHAR2", 36),
            ("ARTIFACT_DIGEST", "VARCHAR2", 71),
            ("VECTOR_DATA", "VECTOR", space.dimensions),
        ),
        checks={
            "S": "SPACE_DIGEST IS NOT NULL",
            "M": "MESSAGE_ID IS NOT NULL",
            "A": "ARTIFACT_DIGEST IS NOT NULL",
            "V": "VECTOR_DATA IS NOT NULL",
            "C": f"SPACE_DIGEST='{space.digest}'",
        },
        key_columns=("ARTIFACT_DIGEST",),
        referenced_table=None,
        foreign_keys={
            "F": (
                "RELEVANCE_VECTOR_PAYLOADS",
                ("ARTIFACT_DIGEST", "MESSAGE_ID"),
                ("ARTIFACT_DIGEST", "VERSION_ID"),
                "CASCADE",
            ),
            "G": (
                "RELEVANCE_VECTOR_ARTIFACTS",
                ("ARTIFACT_DIGEST", "SPACE_DIGEST"),
                ("ARTIFACT_DIGEST", "SPACE_DIGEST"),
                "NO ACTION",
            ),
        },
    )


def create_table_sql(space):
    table = table_name(space)
    return (
        f'CREATE TABLE "{table}" ('
        f'space_digest VARCHAR2(71 CHAR) CONSTRAINT "{table}_S" NOT NULL, '
        f'message_id VARCHAR2(36 CHAR) CONSTRAINT "{table}_M" NOT NULL, '
        f'artifact_digest VARCHAR2(71 CHAR) CONSTRAINT "{table}_A" NOT NULL, '
        f'vector_data VECTOR({space.dimensions}, FLOAT32, DENSE) CONSTRAINT "{table}_V" NOT NULL, '
        f'CONSTRAINT "{table}_P" PRIMARY KEY(artifact_digest), '
        f"CONSTRAINT \"{table}_C\" CHECK(space_digest='{space.digest}'), "
        f'CONSTRAINT "{table}_F" FOREIGN KEY(artifact_digest,message_id) REFERENCES '
        "relevance_vector_payloads(artifact_digest,version_id) ON DELETE CASCADE, "
        f'CONSTRAINT "{table}_G" FOREIGN KEY(artifact_digest,space_digest) REFERENCES '
        "relevance_vector_artifacts(artifact_digest,space_digest))"
    )


def require_ready(connection, space):
    table = table_name(space)
    item = row(
        connection,
        "SELECT s.ready_event_id FROM message_embedding_spaces s "
        "JOIN all_indexes i ON i.owner=SYS_CONTEXT('USERENV','CURRENT_SCHEMA') "
        "AND i.index_name=s.table_name||'_A' AND i.table_name=s.table_name "
        "WHERE s.space_digest=:1 AND s.table_name=:2 AND s.ready_event_id IS NOT NULL "
        "AND i.index_type='VECTOR' AND i.index_subtype='INMEMORY_NEIGHBOR_GRAPH_HNSW' "
        "AND i.status='VALID' AND i.visibility='VISIBLE'",
        (space.digest, table),
    )
    if item is None:
        raise NativeVectorLayoutUnavailable(
            "Set up this conversation embedding space in index settings or run storage-maintain."
        )
    return item["ready_event_id"]


def insert_vectors(connection, space, values):
    """Insert immutable artifacts once; compare an existing artifact byte-for-byte."""
    if not values:
        return
    table = table_name(space)
    markers = ",".join(f":{i}" for i in range(1, len(values) + 1))
    found = {
        item["artifact_digest"]: item
        for item in rows(
            connection,
            f'SELECT artifact_digest,message_id,vector_data FROM "{table}" '
            f"WHERE artifact_digest IN ({markers})",
            tuple(key for key, _, _ in values),
        )
    }
    new = []
    for key, message, data in values:
        if len(data) != space.dimensions * 4:
            raise MessageVectorStorageError(
                "Stored embedding dimensions differ from the configured space."
            )
        existing = found.get(key)
        if existing is None:
            new.append((space.digest, message, key, to_native(data)))
        elif existing["message_id"] != message or from_native(existing["vector_data"]) != data:
            raise MessageVectorStorageError(
                "Stored conversation embedding conflicts with its artifact."
            )
    if new:
        with connection.cursor() as cursor:
            cursor.setinputsizes(None, None, None, DB_TYPE_VECTOR)
            cursor.executemany(
                f'INSERT INTO "{table}" (space_digest,message_id,artifact_digest,vector_data) '
                "VALUES (:1,:2,:3,:4)",
                new,
            )
