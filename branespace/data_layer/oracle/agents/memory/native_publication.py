"""Atomic native mirror of selected Memory vectors; never DDL or model work."""

from dataclasses import dataclass
from types import SimpleNamespace

from branespace.data_layer.common.relevance.vectors.records import space_from_row
from branespace.data_layer.oracle.agents.memory.native_indexes import recipe_identity
from branespace.data_layer.oracle.agents.memory.native_journal import MemoryLayoutJournal
from branespace.data_layer.oracle.agents.memory.native_layout import layout_name
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.models.native_vector_values import from_native
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.kernel.ports.memory.corpus import MemoryCorpusStorageError


@dataclass(frozen=True, slots=True)
class PreparedMemoryLayout:
    identity: str
    table: str
    origin: str
    journal: object


def publish_layout(connection, transactions, *, key, pin, vectors):
    """Called inside the corpus savepoint after the referenced native rows exist.

    A generation with no native preparation intent remains on its declared
    existing storage path. Once an intent exists, missing preparation is an
    error; there is no partial publication or silent omission of the mirror.
    """
    transactions.require_writable(connection)
    prepared = prepared_layout(connection, transactions, key=key, pin=pin)
    if prepared is None:
        return
    table = prepared.table
    bindings = {"key": key, "pin": pin}
    predicates = []
    for index, (memory_id, revision, _) in enumerate(vectors):
        bindings.update({f"memory{index}": memory_id, f"revision{index}": revision})
        predicates.append(f"(memory_id=:memory{index} AND revision=:revision{index})")
    predicate = "scope_key=:key AND generation_pin=:pin AND (" + " OR ".join(predicates) + ")"
    execute(
        connection,
        f'INSERT INTO "{table}" (scope_key,generation_pin,memory_id,revision,vector_data) '
        "SELECT scope_key,generation_pin,memory_id,revision,vector_data FROM memory_corpus_vectors "
        "WHERE " + predicate,
        bindings,
    )
    copied = rows(
        connection,
        f'SELECT memory_id,revision,vector_data FROM "{table}" WHERE ' + predicate,
        bindings,
    )
    wanted = {(memory_id, revision): raw for memory_id, revision, raw in vectors}
    if (
        len(copied) != len(wanted)
        or {(row["memory_id"], row["revision"]): from_native(row["vector_data"]) for row in copied}
        != wanted
    ):
        raise MemoryCorpusStorageError("Native Memory vector copy differs.")


def require_promotable_index(connection, transactions, *, key, pin):
    transactions.require_writable(connection)
    prepared = prepared_layout(connection, transactions, key=key, pin=pin)
    if prepared is None:
        return
    completed = prepared.journal.read("index")
    if completed is None or completed["completion_event_id"] is None:
        raise MemoryCorpusStorageError("Native Memory index has not settled.")


def prepared_layout(connection, transactions, *, key, pin):
    transactions.require_readable(connection)
    parent = row(
        connection,
        "SELECT l.job_id,l.request_digest,g.desired_settings_revision,s.* "
        "FROM memory_corpus_generations g JOIN memory_native_vector_layouts l "
        "ON l.job_id=g.origin_job_id JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest "
        "WHERE g.scope_key=:key AND g.generation_pin=:pin",
        {"key": key, "pin": pin},
    )
    if parent is None:
        from branespace.data_layer.oracle.agents.memory.initial_publication import (
            prepared_initial_layout,
        )

        return prepared_initial_layout(connection, transactions, key=key, pin=pin)
    retained = row(
        connection,
        "SELECT intent_event_id FROM memory_native_vector_steps WHERE job_id=:job AND step='table'",
        {"job": parent["job_id"]},
    )
    event = (
        None
        if retained is None
        else OracleEventStore(connection, transactions).get_event(retained["intent_event_id"])
    )
    if event is None:
        raise MemoryCorpusStorageError("Native Memory layout is not prepared.")
    facts = {
        name: value
        for name, value in event.payload.items()
        if name not in {"request_digest", "step"}
    }
    if (
        facts.get("corpus") != "memory"
        or facts.get("layout_version") != 1
        or any(facts.get(name) != value for name, value in recipe_identity().items())
        or facts.get("job_id") != parent["job_id"]
        or facts.get("scope_key") != key
        or facts.get("generation_pin") != pin
        or facts.get("vector_space") != space_from_row(parent).payload
        or facts.get("desired_settings_revision") != parent["desired_settings_revision"]
        or facts.get("runtime_user") != connection.username.upper()
    ):
        raise MemoryCorpusStorageError("Native Memory preparation differs from publication.")
    journal = MemoryLayoutJournal(
        connection, transactions, SimpleNamespace(job_id=parent["job_id"]), facts
    )
    if any(
        step is None or step["completion_event_id"] is None
        for step in (journal.read("table"), journal.read("grant"))
    ):
        raise MemoryCorpusStorageError("Native Memory preparation has not settled.")
    return PreparedMemoryLayout(parent["job_id"], layout_name(parent["job_id"]), "rebuild", journal)
