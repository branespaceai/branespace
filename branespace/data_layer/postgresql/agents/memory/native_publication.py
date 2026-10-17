"""Atomic native mirror of selected Memory vectors; never DDL or model work."""

from dataclasses import dataclass
from types import SimpleNamespace

from psycopg import sql

from branespace.data_layer.postgresql.agents.memory.native_indexes import recipe_identity
from branespace.data_layer.postgresql.agents.memory.native_journal import MemoryLayoutJournal
from branespace.data_layer.postgresql.agents.memory.native_layout import (
    layout_name,
    require_snapshot,
)
from branespace.data_layer.postgresql.models.native_vector_catalog import extension_profile
from branespace.data_layer.postgresql.models.native_vector_layout import from_native, to_native
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.relevance_vectors.records import space_from_row
from branespace.kernel.ports.memory.corpus import MemoryCorpusStorageError


@dataclass(frozen=True, slots=True)
class PreparedMemoryLayout:
    identity: str
    table: str
    origin: str
    journal: object


def publish_layout(connection, transactions, *, key, pin, vectors):
    transactions.require_writable(connection)
    prepared = prepared_layout(connection, transactions, key=key, pin=pin)
    if prepared is None:
        return
    for memory_id, revision, raw in vectors:
        connection.execute(
            sql.SQL(
                "INSERT INTO {}(scope_key,generation_pin,memory_id,revision,vector_data) VALUES "
                "(%s,%s,%s,%s,%s::real[]::{}.vector)"
            ).format(
                sql.Identifier(prepared.table),
                sql.Identifier(prepared.journal.facts["extension_schema"]),
            ),
            (key, pin, memory_id, revision, to_native(raw)),
        )
        copied = connection.execute(
            sql.SQL(
                "SELECT vector_data::real[] AS vector_data FROM {} WHERE scope_key=%s AND "
                "generation_pin=%s AND memory_id=%s AND revision=%s"
            ).format(sql.Identifier(prepared.table)),
            (key, pin, memory_id, revision),
        ).fetchall()
        if len(copied) != 1 or from_native(copied[0]["vector_data"]) != raw:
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
    require_snapshot(connection)
    parent = connection.execute(
        (
            "SELECT l.job_id,l.request_digest,g.desired_settings_revision,s.* FROM "
            "memory_corpus_generations g JOIN memory_native_vector_layouts l ON "
            "l.job_id=g.origin_job_id JOIN relevance_vector_spaces s ON "
            "s.space_digest=g.space_digest WHERE g.scope_key=%(key)s AND g.generation_pin=%(pin)s"
        ),
        {"key": key, "pin": pin},
    ).fetchone()
    if parent is None:
        from branespace.data_layer.postgresql.agents.memory.initial_publication import (
            prepared_initial_layout,
        )

        return prepared_initial_layout(connection, transactions, key=key, pin=pin)
    retained = connection.execute(
        "SELECT intent_event_id FROM memory_native_vector_steps WHERE job_id=%(job)s AND step='table'",
        {"job": parent["job_id"]},
    ).fetchone()
    event = (
        None
        if retained is None
        else PostgreSQLEventStore(connection, transactions).get_event(retained["intent_event_id"])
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
        or not extension_matches(connection, facts)
        or facts.get("layout_version") != 1
        or any((facts.get(name) != value for name, value in recipe_identity().items()))
        or (facts.get("job_id") != parent["job_id"])
        or (facts.get("scope_key") != key)
        or (facts.get("generation_pin") != pin)
        or (facts.get("vector_space") != space_from_row(parent).payload)
        or (facts.get("desired_settings_revision") != parent["desired_settings_revision"])
        or (facts.get("runtime_user") != connection.info.user)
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


def extension_matches(connection, facts):
    extension = extension_profile(connection)
    return (facts.get("extension_schema"), facts.get("extension_version")) == (
        extension["schema"],
        extension["extversion"],
    )
