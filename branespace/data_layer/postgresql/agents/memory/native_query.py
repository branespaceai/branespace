"""Bounded native Memory nomination and exact hydration in one selected-DB snapshot."""

from psycopg import sql

from branespace.data_layer.common.memory_corpus.store import require_vector_bytes
from branespace.data_layer.postgresql.agents.memory.native_indexes import INDEX_DIGEST, INDEX_KIND
from branespace.data_layer.postgresql.agents.memory.native_layout import (
    generation_definition,
    object_lock_key,
)
from branespace.data_layer.postgresql.agents.memory.native_publication import prepared_layout
from branespace.data_layer.postgresql.models.native_vector_catalog import inspect_definition
from branespace.data_layer.postgresql.models.native_vector_layout import to_native
from branespace.data_layer.postgresql.models.native_vector_scan import (
    query_settings,
    require_ordered_plan,
)
from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusStorageError,
    MemoryNativeSearchProfile,
    MemoryRecallCandidate,
    require_identifier,
)

PROFILE = MemoryNativeSearchProfile(INDEX_KIND, INDEX_DIGEST, "hnsw", "float32", "cosine")


def _prepared(store, owner, pin):
    prepared = prepared_layout(
        store._connection, store._transactions, key=store._key(owner), pin=pin
    )
    if prepared is None:
        return None
    completed = prepared.journal.read("index")
    if completed is None or completed["completion_event_id"] is None:
        raise MemoryCorpusStorageError("Memory native index has not settled.")
    if prepared.origin == "rebuild":
        rebuild = store.read_rebuild(owner=owner, job_id=prepared.identity)
        if rebuild is None or rebuild.state != "promoted":
            raise MemoryCorpusStorageError("Memory native index promotion is unavailable.")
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
    namespace = connection.execute("SELECT current_schema() AS name").fetchone()["name"]
    if not connection.execute(
        "SELECT pg_try_advisory_xact_lock_shared(hashtextextended(%s,0)) AS acquired",
        (object_lock_key(namespace, prepared.identity),),
    ).fetchone()["acquired"]:
        raise MemoryCorpusStorageError("Memory native index maintenance is in progress.")
    if not inspect_definition(
        connection, **generation_definition(prepared.table, key, generation), allow_index=True
    ):
        raise MemoryCorpusStorageError("Exact Memory native index is unavailable.")
    statement = candidate_sql(prepared.table, prepared.journal.facts["extension_schema"])
    parameters = (high_water_sequence, exclude_causal_id, to_native(query_f32le), limit)
    with query_settings(connection):
        require_ordered_plan(connection, statement, parameters, prepared.table)
        found = connection.execute(statement, parameters).fetchall()
    if len(found) > limit or len({v["memory_id"] for v in found}) != len(found):
        raise MemoryCorpusStorageError("Memory native candidates exceeded their bound.")
    if not found:
        return ()
    # Only bounded native nominations are hydrated, on the same caller snapshot.
    pairs = sql.SQL(",").join(sql.SQL("(%s,%s)") for _ in found)
    values = connection.execute(
        sql.SQL(
            "SELECT "
            "v.memory_id,v.revision,v.vector_data,r.proposition_text,t.mutation_sequence,o.causal_exclusion_id"
            " FROM memory_corpus_vectors v JOIN memory_corpus_revisions r ON "
            "r.scope_key=v.scope_key AND r.memory_id=v.memory_id AND r.revision=v.revision JOIN "
            "memory_corpus_retentions t ON t.scope_key=r.scope_key AND "
            "t.observation_id=r.observation_id JOIN memory_corpus_observations o ON "
            "o.scope_key=t.scope_key AND o.observation_id=t.observation_id WHERE v.scope_key=%s "
            "AND v.generation_pin=%s AND (v.memory_id,v.revision) IN ({})"
        ).format(pairs),
        (key, generation_pin, *(part for v in found for part in (v["memory_id"], v["revision"]))),
    ).fetchall()
    expected = {(v["memory_id"], v["revision"]) for v in found}
    if {(v["memory_id"], v["revision"]) for v in values} != expected:
        raise MemoryCorpusStorageError("Memory native candidate revisions differ.")
    if len(values) != len(expected):
        raise MemoryCorpusStorageError("Memory native candidate hydration differs.")
    by_id = {}
    for value in values:
        item = store._item(value)
        require_vector_bytes(item.vector_f32le, generation.vector_space)
        if (
            not 1 <= value["mutation_sequence"] <= high_water_sequence
            or value["causal_exclusion_id"] == exclude_causal_id
        ):
            raise MemoryCorpusStorageError("Memory native candidate eligibility differs.")
        by_id[item.memory_id] = MemoryRecallCandidate(
            value["mutation_sequence"], value["causal_exclusion_id"], item
        )
    return tuple(by_id[v["memory_id"]] for v in found)


def candidate_sql(table, extension_schema):
    # OFFSET 0 keeps source eligibility correlated; LIMIT drives the ordered
    # HNSW scan rather than an unbounded join/sort. The actual plan is checked.
    return sql.SQL(
        "SELECT v.memory_id,v.revision FROM {} v WHERE EXISTS (SELECT 1 FROM "
        "memory_corpus_active a JOIN memory_corpus_items i ON i.scope_key=a.scope_key JOIN "
        "memory_corpus_revisions r ON r.scope_key=i.scope_key AND r.memory_id=i.memory_id AND"
        " r.revision=i.current_revision JOIN memory_corpus_retentions t ON "
        "t.scope_key=r.scope_key AND t.observation_id=r.observation_id JOIN "
        "memory_corpus_observations o ON o.scope_key=t.scope_key AND "
        "o.observation_id=t.observation_id WHERE a.scope_key=v.scope_key AND "
        "a.generation_pin=v.generation_pin AND i.memory_id=v.memory_id AND "
        "i.current_revision=v.revision AND t.mutation_sequence<=%s AND "
        "o.causal_exclusion_id<>%s AND NOT EXISTS (SELECT 1 FROM memory_corpus_tombstones d "
        "WHERE d.scope_key=v.scope_key AND d.memory_id=v.memory_id) OFFSET 0) ORDER BY "
        "v.vector_data OPERATOR({}.<=>) %s::real[]::{}.vector LIMIT %s"
    ).format(
        sql.Identifier(table), sql.Identifier(extension_schema), sql.Identifier(extension_schema)
    )
