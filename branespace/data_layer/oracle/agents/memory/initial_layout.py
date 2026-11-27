"""Initial native Memory identity, definition and canonical Observe custody."""

from hashlib import sha256

from branespace.data_layer.common.memory_corpus.store import SelectedMemoryCorpusStore
from branespace.data_layer.oracle.agents.memory.native_indexes import (
    index_name,
    inspect_index,
    recipe_identity,
)
from branespace.data_layer.oracle.agents.memory.native_layout import (
    create_generation_sql,
    generation_definition,
)
from branespace.data_layer.oracle.database.statements import execute, row
from branespace.data_layer.oracle.models.native_vector_catalog import inspect_definition
from branespace.data_layer.oracle.models.native_vector_journal import LayoutJournal
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.substrate.memory_corpus import OracleMemoryCorpusStore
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
            execute(
                self.connection,
                "INSERT INTO memory_initial_vector_origins(operation_id,intent_event_id,scope_key,"
                "observation_id,generation_pin,space_digest,desired_settings_revision) "
                "VALUES(:operation,:intent,:scope_key,:observation,:pin,:space,:revision)",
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
    return "BMO_" + sha256(operation_id.encode("ascii")).hexdigest()[:24].upper()


def require_initial_target(connection, transactions, request):
    event = OracleEventStore(connection, transactions).get_event(request.intent_event_id)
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
        or facts["binding_digest"] != request.observation.operation_binding_digest
        or facts["parent_operation_id"] != request.observation.causal_exclusion_id
    ):
        raise CoreStorageUnavailable("Initial Memory Observe intent differs.")
    if (
        row(
            connection,
            "SELECT 1 FROM events WHERE source=:source AND event_type=:kind "
            "AND JSON_VALUE(payload_json,'$.operation_id')=:operation FETCH FIRST 1 ROW ONLY",
            {
                "source": MEMORY_OPERATION_EVENT_SOURCE,
                "kind": MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                "operation": request.operation_id,
            },
        )
        is not None
    ):
        raise CoreStorageUnavailable("Initial Memory Observe operation has ended.")
    store = OracleMemoryCorpusStore(
        connection, transactions, require_readable=lambda: transactions.require_readable(connection)
    )
    current = store.snapshot(owner=request.owner)
    receipt = store.read_receipt(
        owner=request.owner, observation_id=request.observation.observation_id
    )
    if (
        current.generation is not None
        or receipt is None
        or receipt.identity != request.observation
        or receipt.disposition != "reserved"
    ):
        raise CoreStorageUnavailable("Initial Memory source is no longer empty and reserved.")
    key = store._key(request.owner)
    prior = row(
        connection,
        "SELECT operation_id FROM memory_initial_vector_origins WHERE scope_key=:key AND observation_id=:observation",
        {"key": key, "observation": request.observation.observation_id},
    )
    if prior is not None and prior["operation_id"] != request.operation_id:
        raise CoreStorageUnavailable("Initial Memory preparation belongs to an earlier operation.")
    return store, key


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
    table = initial_layout_name(request.operation_id)
    return inspect_definition(
        connection,
        **initial_definition(request),
        vector_index_name=index_name(table) if allow_index else None,
        inspect_vector_index=lambda: inspect_index(connection, table, empty_at_build=True),
    )


def initial_create_sql(request):
    return create_generation_sql(initial_definition(request))
