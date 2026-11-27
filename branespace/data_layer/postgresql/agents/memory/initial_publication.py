"""Validate first-retention native intent against its normalized observation facts."""

from types import SimpleNamespace

from branespace.data_layer.common.relevance.vectors.records import space_from_row
from branespace.data_layer.postgresql.agents.memory.initial_layout import (
    InitialMemoryLayoutJournal,
    initial_layout_name,
)
from branespace.data_layer.postgresql.agents.memory.native_indexes import recipe_identity
from branespace.data_layer.postgresql.agents.memory.native_layout import require_snapshot
from branespace.data_layer.postgresql.agents.memory.native_publication import (
    PreparedMemoryLayout,
    extension_matches,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    parse_memory_operation_intent_payload,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusStorageError


def prepared_initial_layout(connection, transactions, *, key, pin):
    require_snapshot(connection)
    parent = connection.execute(
        (
            "SELECT o.operation_id,o.intent_event_id,o.observation_id,o.generation_pin AS "
            "prepared_pin,o.space_digest AS prepared_space,o.desired_settings_revision AS "
            "prepared_revision,g.desired_settings_revision,b.operation_binding_digest,b.causal_exclusion_id,c.plugin_id,c.memory_scope_id,s.*"
            " FROM memory_corpus_generations g JOIN memory_initial_vector_origins o ON "
            "o.scope_key=g.scope_key AND o.observation_id=g.origin_observation_id JOIN "
            "memory_corpus_observations b ON b.scope_key=o.scope_key AND "
            "b.observation_id=o.observation_id JOIN memory_corpus_scopes c ON "
            "c.scope_key=g.scope_key JOIN relevance_vector_spaces s ON "
            "s.space_digest=g.space_digest WHERE g.scope_key=%(key)s AND g.generation_pin=%(pin)s"
        ),
        {"key": key, "pin": pin},
    ).fetchone()
    if parent is None:
        return None
    retained = connection.execute(
        "SELECT intent_event_id FROM memory_initial_vector_steps WHERE operation_id=%(id)s AND step='table'",
        {"id": parent["operation_id"]},
    ).fetchone()
    events = PostgreSQLEventStore(connection, transactions)
    entered = None if retained is None else events.get_event(retained["intent_event_id"])
    intent = events.get_event(parent["intent_event_id"])
    if entered is None or intent is None or intent.sequence >= entered.sequence:
        raise MemoryCorpusStorageError("Initial Memory preparation intent is unavailable.")
    facts = {
        name: value
        for name, value in entered.payload.items()
        if name not in {"request_digest", "step"}
    }
    expected = {
        "corpus": "memory",
        "origin": "initial",
        "layout_version": 1,
        **recipe_identity(),
        "operation_id": parent["operation_id"],
        "intent_event_id": parent["intent_event_id"],
        "plugin_id": parent["plugin_id"],
        "memory_scope_id": parent["memory_scope_id"],
        "scope_key": key,
        "observation_id": parent["observation_id"],
        "operation_binding_digest": parent["operation_binding_digest"],
        "causal_exclusion_id": parent["causal_exclusion_id"],
        "generation_pin": pin,
        "vector_space": space_from_row(parent).payload,
        "desired_settings_revision": parent["desired_settings_revision"],
        "runtime_user": connection.info.user,
        "empty_at_build": True,
    }
    if (
        not extension_matches(connection, facts)
        or any((facts.get(name) != value for name, value in expected.items()))
        or parent["prepared_pin"] != pin
        or parent["prepared_space"] != parent["space_digest"]
        or (parent["prepared_revision"] != parent["desired_settings_revision"])
        or (intent.source != MEMORY_OPERATION_EVENT_SOURCE)
        or (intent.event_type != MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE)
    ):
        raise MemoryCorpusStorageError("Initial Memory preparation differs from publication.")
    authority = parse_memory_operation_intent_payload(intent.payload)
    if (
        authority["operation_id"] != parent["operation_id"]
        or authority["capability_name"] != "memory.observe"
        or authority["selected_provider_plugin_id"] != parent["plugin_id"]
        or (authority["binding_digest"] != parent["operation_binding_digest"])
        or (authority["parent_operation_id"] != parent["causal_exclusion_id"])
    ):
        raise MemoryCorpusStorageError("Initial Memory preparation authority differs.")
    journal = InitialMemoryLayoutJournal(
        connection, transactions, SimpleNamespace(operation_id=parent["operation_id"]), facts
    )
    if any(
        step is None or step["completion_event_id"] is None
        for step in (journal.read("table"), journal.read("grant"), journal.read("index"))
    ):
        raise MemoryCorpusStorageError("Initial Memory native index has not settled.")
    return PreparedMemoryLayout(
        parent["operation_id"], initial_layout_name(parent["operation_id"]), "initial", journal
    )
