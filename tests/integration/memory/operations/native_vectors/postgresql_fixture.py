"""Fresh selected PostgreSQL Memory scopes and real Observe intent."""

from dataclasses import replace
from unittest.mock import Mock
from uuid import uuid4

from branespace.data_layer.postgresql.database.destination import PostgreSQLCoreDestination
from branespace.data_layer.postgresql.runtime.provider import compose_core_storage
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    memory_operation_intent_payload,
)
from branespace.kernel.domain.substrate.secrets import SecretValue
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from branespace.kernel.ports.memory.native_initial_layouts import MemoryInitialVectorLayoutRequest
from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext
from tests.integration.memory.operations.execution.test_memory_operation_invocation_events import (
    observe_fact_arguments,
)
from tests.integration.memory.provider_database.test_selected_corpus import MemoryCorpusContract
from tests.integration.relevance.native_vectors.postgresql_fixture import (
    NativePostgreSQLVectorFixture,
)


class PostgreSQLMemoryFixture(NativePostgreSQLVectorFixture):
    facts = MemoryCorpusContract.facts
    publish = MemoryCorpusContract.publish

    def setUp(self):
        super().setUp()
        self.operator = self.owner
        self.engine = "postgresql"
        target = PostgreSQLCoreDestination(
            self.operator.host,
            self.operator.port,
            self.operator.database,
            self.operator.namespace,
            self.runtime.user,
            self.operator.user,
            "fixture:runtime",
            "fixture:operator",
            transport="local-tcp",
        )
        vault = Mock()
        vault.read_secret.side_effect = AssertionError("Credentials read during inert composition")
        services = compose_core_storage(CoreStorageContext(self.revision, target.to_bytes(), vault))
        self.addCleanup(services.close)
        vault.read_secret.assert_not_called()
        vault.read_secret.side_effect = lambda ref: SecretValue(
            self.runtime.password() if ref.name == "runtime" else self.operator.password()
        )
        self.provider = services.conversations
        self.provisioner = services.memory_native_vector_layouts
        self.assertIsNotNone(self.provisioner)

    def initial_request(self, *, dimensions=768):
        owner, observation, generation, items = self.facts(
            dimensions=dimensions, owner=MemoryCorpusOwner("test.memory.p" + uuid4().hex, "scope")
        )
        arguments = observe_fact_arguments(provider_plugin_id=owner.plugin_id)
        arguments.update(
            operation_id=str(uuid4()), parent_operation_id=observation.causal_exclusion_id
        )
        observation = replace(observation, operation_binding_digest=arguments["binding"].digest)
        with self.provider.session() as session, session.transaction() as scope:
            event = session.events.append(
                event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                source=MEMORY_OPERATION_EVENT_SOURCE,
                actor_id="ai.branespace.agent.fixture",
                payload=memory_operation_intent_payload(**arguments),
            )
            session.memory_corpus.reserve(
                owner=owner, observation=observation, expected_generation_pin=None, scope=scope
            )
        return (
            MemoryInitialVectorLayoutRequest(
                arguments["operation_id"], event.id, owner, observation, generation
            ),
            items,
            arguments,
        )

    def retain_initial(self, request, items):
        with self.provider.session() as session, session.transaction() as scope:
            return session.memory_corpus.retain(
                owner=request.owner,
                observation=request.observation,
                expected_generation_pin=None,
                generation=request.generation,
                items=items,
                scope=scope,
            )

    def native_query(self, request, items, **changes):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            snapshot = session.memory_corpus.snapshot(owner=request.owner)
            profile = session.memory_corpus.native_search_profile(
                owner=request.owner, generation_pin=request.generation.generation_pin
            )
            self.assertIsNotNone(profile)
            values = dict(
                owner=request.owner,
                generation_pin=request.generation.generation_pin,
                high_water_sequence=snapshot.high_water_sequence,
                exclude_causal_id="excluded",
                profile=profile,
                query_f32le=items[0].vector_f32le,
                limit=32,
            )
            values.update(changes)
            return session.memory_corpus.search_native(**values)
