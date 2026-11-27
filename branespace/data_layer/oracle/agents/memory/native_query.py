"""Selected-Oracle Memory ANN nomination; no DDL or plugin ranking policy."""

from branespace.data_layer.common.memory_corpus.store import require_vector_bytes
from branespace.data_layer.oracle.agents.memory.native_indexes import (
    INDEX_DIGEST,
    INDEX_KIND,
    INDEX_RECIPE,
    index_name,
)
from branespace.data_layer.oracle.agents.memory.native_publication import prepared_layout
from branespace.data_layer.oracle.database.locks import session_lock
from branespace.data_layer.oracle.database.statements import row, rows
from branespace.data_layer.oracle.models.native_vector_indexes import require_ivf_recipe
from branespace.data_layer.oracle.models.native_vector_values import to_native
from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusStorageError,
    MemoryNativeSearchProfile,
    MemoryRecallCandidate,
    require_identifier,
)

PROFILE = MemoryNativeSearchProfile(INDEX_KIND, INDEX_DIGEST, "ivf", "float32", "cosine")


def _prepared(store, owner, pin):
    prepared = prepared_layout(
        store._connection, store._transactions, key=store._key(owner), pin=pin
    )
    if prepared is None:
        return None
    completed = prepared.journal.read("index")
    if completed is None or completed["completion_event_id"] is None:
        raise MemoryCorpusStorageError("Memory native index has not settled.")
    return prepared


def search_profile(store, *, owner, pin):
    return None if _prepared(store, owner, pin) is None else PROFILE


def search_candidates(
    store,
    *,
    owner,
    generation_pin,
    high_water_sequence,
    exclude_causal_id,
    profile,
    query_f32le,
    limit=32,
):
    store._require_readable()
    require_identifier(generation_pin)
    require_identifier(exclude_causal_id)
    if (
        type(profile) is not MemoryNativeSearchProfile
        or profile != PROFILE
        or type(high_water_sequence) is not int
        or not 0 <= high_water_sequence <= 9_007_199_254_740_991
        or type(limit) is not int
        or not 1 <= limit <= 32
    ):
        raise MemoryCorpusStorageError("Memory native candidate request is invalid.")
    key = store._key(owner)
    generation = store._expect(key, generation_pin)
    require_vector_bytes(query_f32le, generation.vector_space)
    prepared = _prepared(store, owner, generation_pin)
    if prepared is None:
        raise MemoryCorpusStorageError("Memory native index is unavailable.")
    connection = store._connection
    namespace = row(connection, "SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS name FROM dual")[
        "name"
    ]
    with session_lock(
        connection, namespace, "memory-vector:" + prepared.identity, shared=True
    ) as custody:
        require_query_index(store, namespace, owner, prepared)
        found = rows(
            connection,
            candidate_sql(prepared.table),
            {
                "owner_key": key,
                "pin": generation_pin,
                "high_water": high_water_sequence,
                "excluded": exclude_causal_id,
                "query_vector": to_native(query_f32le),
                "candidate_count": limit,
            },
        )
        custody.require_held()
    if len(found) > limit or len({v["memory_id"] for v in found}) != len(found):
        raise MemoryCorpusStorageError("Memory native candidates exceeded their bound.")
    result = []
    for value in found:
        item = store._item(value)
        require_vector_bytes(item.vector_f32le, generation.vector_space)
        if (
            not 1 <= value["mutation_sequence"] <= high_water_sequence
            or value["causal_exclusion_id"] == exclude_causal_id
        ):
            raise MemoryCorpusStorageError("Memory native candidate eligibility differs.")
        result.append(
            MemoryRecallCandidate(value["mutation_sequence"], value["causal_exclusion_id"], item)
        )
    return tuple(result)


def require_query_index(store, namespace, owner, prepared):
    connection = store._connection
    table, index = prepared.table, index_name(prepared.table)
    actual = row(
        connection,
        "SELECT table_owner,table_name,index_type,index_subtype,status,visibility,uniqueness,degree "
        "FROM all_indexes WHERE owner=:owner AND index_name=:name",
        {"owner": namespace, "name": index},
    )
    if (
        actual is None
        or {k: v for k, v in actual.items() if k != "degree"}
        != {
            "table_owner": namespace,
            "table_name": table,
            "index_type": "VECTOR",
            "index_subtype": "NEIGHBOR_PARTITIONS_IVF",
            "status": "VALID",
            "visibility": "VISIBLE",
            "uniqueness": "NONUNIQUE",
        }
        or actual["degree"].strip() != "1"
    ):
        raise MemoryCorpusStorageError("Exact Memory native index is unavailable.")
    metadata = row(
        connection,
        "SELECT definition FROM memory_vector_index_metadata WHERE layout_id=:id AND origin_kind=:origin",
        {"id": prepared.identity, "origin": prepared.origin},
    )
    empty = True
    if prepared.origin == "rebuild":
        rebuild = store.read_rebuild(owner=owner, job_id=prepared.identity)
        if rebuild is None or rebuild.state != "promoted":
            raise MemoryCorpusStorageError("Memory native index promotion is unavailable.")
        empty = rebuild.checkpoint_sequence == 0
    if metadata is None:
        raise MemoryCorpusStorageError("Memory native index definition is unavailable.")
    require_ivf_recipe(
        metadata["definition"],
        namespace,
        table=table,
        index=index,
        recipe=INDEX_RECIPE,
        empty=empty,
    )


def candidate_sql(table):
    index = index_name(table)
    # Eligibility precedes native top-k. The explicit minimum enables iterative
    # IVF nomination when many near neighbours are excluded by relational facts.
    return (
        f"SELECT /*+ IVF_ITERATION VECTOR_INDEX_TRANSFORM(v {index} PRE_FILTER_WITHOUT_JOIN_BACK) */ "
        f"/* MEMORY_NATIVE_{table} */ v.memory_id,v.revision,v.vector_data,"
        "r.proposition_text,t.mutation_sequence,o.causal_exclusion_id "
        f'FROM "{table}" v '
        "JOIN memory_corpus_active a ON a.scope_key=v.scope_key AND a.generation_pin=v.generation_pin "
        "JOIN memory_corpus_items i ON i.scope_key=v.scope_key AND i.memory_id=v.memory_id "
        "AND i.current_revision=v.revision "
        "JOIN memory_corpus_revisions r ON r.scope_key=v.scope_key AND r.memory_id=v.memory_id "
        "AND r.revision=v.revision "
        "JOIN memory_corpus_retentions t ON t.scope_key=r.scope_key AND t.observation_id=r.observation_id "
        "JOIN memory_corpus_observations o ON o.scope_key=t.scope_key AND o.observation_id=t.observation_id "
        "LEFT JOIN memory_corpus_tombstones d ON d.scope_key=v.scope_key AND d.memory_id=v.memory_id "
        "WHERE v.scope_key=:owner_key AND v.generation_pin=:pin AND t.mutation_sequence<=:high_water "
        "AND o.causal_exclusion_id<>:excluded AND d.memory_id IS NULL "
        "ORDER BY VECTOR_DISTANCE(v.vector_data,:query_vector,COSINE) "
        "FETCH FIRST :candidate_count TO :candidate_count ROWS ONLY "
        f"WITH TARGET ACCURACY {INDEX_RECIPE['target_accuracy']}"
    )
