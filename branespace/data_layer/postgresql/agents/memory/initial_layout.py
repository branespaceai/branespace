"""Initial native Memory identity, definition and canonical Observe custody."""

from hashlib import sha256

from branespace.data_layer.common.memory_corpus.store import SelectedMemoryCorpusStore
from branespace.data_layer.postgresql.agents.memory.native_indexes import recipe_identity
from branespace.data_layer.postgresql.agents.memory.native_layout import (
    create_generation_sql,
    generation_definition,
    require_snapshot,
)
from branespace.data_layer.postgresql.models.native_vector_catalog import inspect_definition
from branespace.data_layer.postgresql.models.native_vector_journal import LayoutJournal
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.substrate.memory_corpus import PostgreSQLMemoryCorpusStore
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    parse_memory_operation_intent_payload,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class InitialMemoryLayoutJournal(LayoutJournal):
    layouts_table = "memory_initial_vector_layouts"
    steps_table = "memory_initial_vector_steps"
    identity_column = "operation_id"

    def enter(self, step):
        if self.read(step) is None and step == "table":
            self.transactions.require_writable(self.connection)
            self.connection.execute(
                (
                    "INSERT INTO "
                    "memory_initial_vector_origins(operation_id,intent_event_id,scope_key,observation_id,generation_pin,space_digest,desired_settings_revision)"
                    " "
                    "VALUES(%(operation)s,%(intent)s,%(scope_key)s,%(observation)s,%(pin)s,%(space)s,%(revision)s)"
                ),
                {
                    "operation": self.identity,
                    "intent": self.request.intent_event_id,
                    "scope_key": SelectedMemoryCorpusStore._key(self.request.owner),
                    "observation": self.request.observation.observation_id,
                    "pin": self.request.generation.generation_pin,
                    "space": self.request.generation.vector_space.digest,
                    "revision": self.request.generation.desired_settings_revision,
                },
            )
        return super().enter(step)


def initial_layout_name(operation_id):
    return "bmo_" + sha256(operation_id.encode("ascii")).hexdigest()[:24]


def require_initial_target(connection, transactions, request):
    event = PostgreSQLEventStore(connection, transactions).get_event(request.intent_event_id)
    if (
        event is None
        or event.source != MEMORY_OPERATION_EVENT_SOURCE
        or event.event_type != MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE
    ):
        raise CoreStorageUnavailable("Initial Memory Observe intent is unavailable.")
    facts = parse_memory_operation_intent_payload(event.payload)
    if (
        facts["operation_id"] != request.operation_id
        or facts["capability_name"] != "memory.observe"
        or facts["selected_provider_plugin_id"] != request.owner.plugin_id
        or (facts["binding_digest"] != request.observation.operation_binding_digest)
        or (facts["parent_operation_id"] != request.observation.causal_exclusion_id)
    ):
        raise CoreStorageUnavailable("Initial Memory Observe intent differs.")
    if (
        connection.execute(
            (
                "SELECT 1 FROM events WHERE source=%(source)s AND event_type=%(kind)s AND "
                "payload_json::jsonb->>'operation_id'=%(operation)s LIMIT 1"
            ),
            {
                "source": MEMORY_OPERATION_EVENT_SOURCE,
                "kind": MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                "operation": request.operation_id,
            },
        ).fetchone()
        is not None
    ):
        raise CoreStorageUnavailable("Initial Memory Observe operation has ended.")
    store = PostgreSQLMemoryCorpusStore(
        connection, transactions, require_readable=lambda: require_snapshot(connection)
    )
    current = store.snapshot(owner=request.owner)
    receipt = store.read_receipt(
        owner=request.owner, observation_id=request.observation.observation_id
    )
    if (
        current.generation is not None
        or receipt is None
        or receipt.identity != request.observation
        or (receipt.disposition != "reserved")
    ):
        raise CoreStorageUnavailable("Initial Memory source is no longer empty and reserved.")
    key = store._key(request.owner)
    prior = connection.execute(
        (
            "SELECT operation_id FROM memory_initial_vector_origins WHERE scope_key=%(key)s AND "
            "observation_id=%(observation)s"
        ),
        {"key": key, "observation": request.observation.observation_id},
    ).fetchone()
    if prior is not None and prior["operation_id"] != request.operation_id:
        raise CoreStorageUnavailable("Initial Memory preparation belongs to an earlier operation.")
    return (store, key)


def initial_facts(request, revision, history, runtime_user):
    return {
        "corpus": "memory",
        "origin": "initial",
        "layout_version": 1,
        **recipe_identity(),
        "operation_id": request.operation_id,
        "intent_event_id": request.intent_event_id,
        "plugin_id": request.owner.plugin_id,
        "memory_scope_id": request.owner.memory_scope_id,
        "scope_key": SelectedMemoryCorpusStore._key(request.owner),
        "observation_id": request.observation.observation_id,
        "operation_binding_digest": request.observation.operation_binding_digest,
        "causal_exclusion_id": request.observation.causal_exclusion_id,
        "generation_pin": request.generation.generation_pin,
        "vector_space": request.generation.vector_space.payload,
        "desired_settings_revision": request.generation.desired_settings_revision,
        "storage_revision": revision.to_payload(),
        "history": history.to_payload(),
        "runtime_user": runtime_user,
        "empty_at_build": True,
    }


def initial_definition(request):
    return generation_definition(
        initial_layout_name(request.operation_id),
        SelectedMemoryCorpusStore._key(request.owner),
        request.generation,
    )


def inspect_initial_layout(connection, request, *, allow_index=False):
    return inspect_definition(connection, **initial_definition(request), allow_index=allow_index)


def initial_create_sql(request, extension_schema):
    return create_generation_sql(
        initial_layout_name(request.operation_id),
        SelectedMemoryCorpusStore._key(request.owner),
        request.generation,
        extension_schema,
    )
