"""Disposable initial Memory preparation under a real retained Observe intent."""

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    memory_operation_intent_payload,
    memory_operation_outcome_payload,
)
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStorageUnavailable
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner, MemoryCorpusStorageError
from branespace.kernel.ports.memory.native_initial_layouts import MemoryInitialVectorLayoutRequest
from tests.integration.memory.operations.execution.test_memory_operation_invocation_events import (
    observe_fact_arguments,
)
from tests.integration.memory.provider_database.test_selected_corpus import MemoryCorpusContract
from tests.integration.relevance.storage.fixture import OracleVectorFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

if ORACLE_AVAILABLE:
    from branespace.data_layer.oracle.agents.memory import native_publication
    from branespace.data_layer.oracle.agents.memory.initial_layout import (
        initial_create_sql,
        initial_layout_name,
        inspect_initial_layout,
    )
    from branespace.data_layer.oracle.agents.memory.native_provisioning import (
        OracleMemoryNativeVectorLayoutProvisioner,
    )
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.statements import execute, row, rows
    from branespace.data_layer.oracle.models import native_vector_provisioning as steps
    from branespace.data_layer.oracle.models.native_vector_values import to_native


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleInitialMemoryNativeTests(OracleVectorFixture, unittest.TestCase):
    facts = MemoryCorpusContract.facts
    publish = MemoryCorpusContract.publish

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with cls.admin() as connection, connection.cursor() as cursor:
            for view in ("V_$SQL", "V_$SQL_PLAN"):
                cursor.execute(f"GRANT SELECT ON SYS.{view} TO {cls.owner.user}")

    def setUp(self):
        super().setUp()
        self.revision = CoreStorageRevision(
            self.initialization_identity, 1, "2" * 64, self.initialization_identity.bootstrap_digest
        )
        self.provisioner = OracleMemoryNativeVectorLayoutProvisioner(
            self.owner, self.runtime, self.revision
        )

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
        request = MemoryInitialVectorLayoutRequest(
            arguments["operation_id"], event.id, owner, observation, generation
        )
        return request, items, arguments

    def test_prepares_exact_dimensions_without_activating_or_retaining(self):
        for dimensions in (768, 1536):
            with self.subTest(dimensions=dimensions):
                request, _items, _arguments = self.initial_request(dimensions=dimensions)
                result = self.provisioner.prepare_initial_layout(request)
                with patch.object(steps, "execute", side_effect=AssertionError("DDL repeated")):
                    self.assertEqual(self.provisioner.prepare_initial_layout(request), result)
                with open_connection(self.owner) as connection:
                    self.assertTrue(inspect_initial_layout(connection, request, allow_index=True))
                with self.provider.session(readonly=True) as session, session.read_snapshot():
                    snapshot = session.memory_corpus.snapshot(owner=request.owner)
                    receipt = session.memory_corpus.read_receipt(
                        owner=request.owner, observation_id=request.observation.observation_id
                    )
                    self.assertIsNone(snapshot.generation)
                    self.assertEqual(snapshot.high_water_sequence, 0)
                    self.assertEqual(receipt.disposition, "reserved")
                    self.assertFalse(receipt.items)
                    event = session.events.get_event(result.completion_event_id)
                    self.assertEqual(
                        event.payload["vector_space"], request.generation.vector_space.payload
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

    def native_query(self, request, items):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            snapshot = session.memory_corpus.snapshot(owner=request.owner)
            profile = session.memory_corpus.native_search_profile(
                owner=request.owner,
                generation_pin=request.generation.generation_pin,
            )
            self.assertIsNotNone(profile)
            return session.memory_corpus.search_native(
                owner=request.owner,
                generation_pin=request.generation.generation_pin,
                high_water_sequence=snapshot.high_water_sequence,
                exclude_causal_id="excluded",
                profile=profile,
                query_f32le=items[0].vector_f32le,
                limit=32,
            )

    def test_first_retention_is_atomic_and_native_recall_uses_index(self):
        request, items, _arguments = self.initial_request()
        self.provisioner.prepare_initial_layout(request)
        receipt = self.retain_initial(request, items)
        self.assertEqual(receipt.items, items)
        self.assertEqual({v.item for v in self.native_query(request, items)}, set(items))
        with open_connection(self.owner) as connection:
            statement = row(
                connection,
                "SELECT sql_id,child_number FROM v$sql WHERE parsing_schema_name=:owner "
                "AND parsing_user_id=(SELECT user_id FROM all_users WHERE username=:principal) "
                "AND INSTR(sql_text,:marker)>0 ORDER BY last_active_time DESC FETCH FIRST 1 ROW ONLY",
                {
                    "owner": self.owner.user,
                    "principal": self.runtime.user,
                    "marker": "MEMORY_NATIVE_" + initial_layout_name(request.operation_id),
                },
            )
            self.assertIsNotNone(statement)
            plan = rows(
                connection,
                "SELECT operation,options FROM v$sql_plan "
                "WHERE sql_id=:id AND child_number=:child ORDER BY id",
                {"id": statement["sql_id"], "child": statement["child_number"]},
            )
        self.assertTrue(any(v["operation"] == "VECTOR INDEX" for v in plan), plan)
        print(
            "Initial Memory executed plan:",
            [(v["operation"], v["options"]) for v in plan],
            flush=True,
        )

    def test_failed_native_copy_rolls_back_generation_items_and_receipt(self):
        request, items, _arguments = self.initial_request()
        self.provisioner.prepare_initial_layout(request)

        def fail_after_native_insert(connection, statement, bindings):
            execute(connection, statement, bindings)
            raise RuntimeError("synthetic publication failure")

        with (
            patch.object(native_publication, "execute", side_effect=fail_after_native_insert),
            self.assertRaises(RuntimeError),
        ):
            self.retain_initial(request, items)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.memory_corpus.snapshot(owner=request.owner).generation)
            self.assertEqual(
                session.memory_corpus.read_receipt(
                    owner=request.owner, observation_id=request.observation.observation_id
                ).disposition,
                "reserved",
            )
        with open_connection(self.owner) as connection:
            self.assertEqual(
                row(
                    connection,
                    f'SELECT COUNT(*) AS n FROM "{initial_layout_name(request.operation_id)}"',
                )["n"],
                0,
            )
        self.assertEqual(self.retain_initial(request, items).items, items)
        self.assertEqual({v.item for v in self.native_query(request, items)}, set(items))

    def assert_reserved(self, request):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.memory_corpus.snapshot(owner=request.owner).generation)
            receipt = session.memory_corpus.read_receipt(
                owner=request.owner, observation_id=request.observation.observation_id
            )
            self.assertEqual(receipt.disposition, "reserved")
            self.assertFalse(receipt.items)

    def lose_ack(self, request, prefix):
        def lose(connection, statement):
            result = execute(connection, statement)
            if statement.startswith(prefix):
                raise TimeoutError("synthetic lost acknowledgement")
            return result

        with patch.object(steps, "execute", side_effect=lose), self.assertRaises(TimeoutError):
            self.provisioner.prepare_initial_layout(request)

    def test_wrong_intent_owner_binding_and_engine_cannot_enter_ddl(self):
        request, _items, _arguments = self.initial_request()
        invalid = (
            replace(request, operation_id=str(uuid4())),
            replace(request, intent_event_id=str(uuid4())),
            replace(request, owner=replace(request.owner, memory_scope_id="foreign")),
            replace(
                request,
                observation=replace(
                    request.observation, operation_binding_digest="sha256:" + "f" * 64
                ),
            ),
        )
        for value in invalid:
            with (
                self.subTest(value=value),
                patch.object(steps, "execute", side_effect=AssertionError("DDL entered")),
                self.assertRaises(CoreStorageUnavailable),
            ):
                self.provisioner.prepare_initial_layout(value)
        with (
            patch(
                "branespace.data_layer.oracle.agents.memory.initial_provisioning.admitted_index_version",
                return_value=False,
            ),
            patch.object(steps, "execute", side_effect=AssertionError("DDL entered")),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.provisioner.prepare_initial_layout(request)
        self.assert_reserved(request)

    def test_terminal_observe_stops_even_after_table_was_created(self):
        request, _items, arguments = self.initial_request()
        self.lose_ack(request, "CREATE TABLE")
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                source=MEMORY_OPERATION_EVENT_SOURCE,
                actor_id="ai.branespace.agent.fixture",
                payload=memory_operation_outcome_payload(
                    **arguments,
                    outcome_state="failed",
                    outcome_reason=MEMORY_OPERATION_PROVIDER_FAILED_REASON,
                    recall_item_count=None,
                    observe_disposition=None,
                ),
            )
        with (
            patch.object(steps, "execute", side_effect=AssertionError("DDL continued")),
            self.assertRaisesRegex(CoreStorageUnavailable, "operation has ended"),
        ):
            self.provisioner.prepare_initial_layout(request)
        self.assert_reserved(request)

    def test_lost_ack_reconciles_without_replaying_entered_ddl(self):
        for prefix, remaining in (("CREATE TABLE", 2), ("GRANT ", 1), ("CREATE VECTOR INDEX", 0)):
            with self.subTest(prefix=prefix):
                request, items, _arguments = self.initial_request()
                self.lose_ack(request, prefix)
                with self.assertRaises(MemoryCorpusStorageError):
                    self.retain_initial(request, items)
                self.assert_reserved(request)
                statements = []

                def capture(connection, statement, captured=statements):
                    captured.append(statement)
                    return execute(connection, statement)

                with patch.object(steps, "execute", side_effect=capture):
                    self.provisioner.prepare_initial_layout(request)
                self.assertEqual(len(statements), remaining)
                self.assertFalse(any(v.startswith(prefix) for v in statements))
                self.assertEqual(self.retain_initial(request, items).items, items)

    def test_absent_after_intent_remains_unresolved(self):
        request, _items, _arguments = self.initial_request()
        with (
            patch.object(steps, "execute", side_effect=TimeoutError("synthetic timeout")),
            self.assertRaises(TimeoutError),
        ):
            self.provisioner.prepare_initial_layout(request)
        with (
            patch.object(steps, "execute", side_effect=AssertionError("DDL replayed")),
            self.assertRaisesRegex(CoreStorageUnavailable, "outcome is unresolved"),
        ):
            self.provisioner.prepare_initial_layout(request)
        self.assert_reserved(request)

    def test_foreign_or_changed_catalog_is_never_adopted(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                request, _items, _arguments = self.initial_request()
                table = initial_layout_name(request.operation_id)
                if changed:
                    self.lose_ack(request, "CREATE TABLE")
                with open_connection(self.owner) as connection:
                    if changed:
                        execute(connection, f'ALTER TABLE "{table}" DROP CONSTRAINT "{table}_F"')
                    else:
                        execute(connection, initial_create_sql(request))
                with self.assertRaises(CoreStorageUnavailable):
                    self.provisioner.prepare_initial_layout(request)
                self.assert_reserved(request)

    def test_prepared_generation_cannot_be_substituted_and_runtime_cannot_mutate_intent(self):
        request, items, _arguments = self.initial_request()
        self.provisioner.prepare_initial_layout(request)
        for generation in (
            replace(request.generation, generation_pin="different"),
            replace(request.generation, desired_settings_revision="different"),
            replace(
                request.generation,
                vector_space=replace(
                    request.generation.vector_space,
                    payload={**request.generation.vector_space.payload, "model_id": "different"},
                ),
            ),
        ):
            with self.subTest(generation=generation), self.assertRaises(MemoryCorpusStorageError):
                self.retain_initial(replace(request, generation=generation), items)
            self.assert_reserved(request)
        with open_connection(self.runtime) as connection:
            for table in (
                "memory_initial_vector_origins",
                "memory_initial_vector_layouts",
                "memory_initial_vector_steps",
            ):
                with self.subTest(table=table), self.assertRaises(self.native_error) as caught:
                    execute(
                        connection,
                        f"DELETE FROM {table} WHERE operation_id=:id",
                        {"id": request.operation_id},
                    )
                self.assertIn(caught.exception.args[0].code, {1031, 41900})
                connection.rollback()
            with self.assertRaises(self.native_error) as caught:
                execute(connection, f'CREATE TABLE "NO_{uuid4().hex[:16].upper()}" (id NUMBER)')
            self.assertEqual(caught.exception.args[0].code, 1031)
        self.retain_initial(request, items)
        with (
            open_connection(self.runtime) as connection,
            self.assertRaises(self.native_error) as caught,
        ):
            execute(
                connection,
                f'INSERT INTO "{initial_layout_name(request.operation_id)}" '
                "(scope_key,generation_pin,memory_id,revision,vector_data) "
                "SELECT scope_key,generation_pin,:missing,1,:vector FROM memory_corpus_active "
                "WHERE generation_pin=:pin",
                {
                    "missing": str(uuid4()),
                    "vector": to_native(items[0].vector_f32le),
                    "pin": request.generation.generation_pin,
                },
            )
        self.assertEqual(caught.exception.args[0].code, 2291)
        with (
            patch.object(steps, "execute", side_effect=AssertionError("DDL after publication")),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.provisioner.prepare_initial_layout(request)

    def test_another_valid_observe_cannot_take_over_unresolved_preparation(self):
        request, _items, arguments = self.initial_request()
        self.lose_ack(request, "CREATE TABLE")
        arguments["operation_id"] = str(uuid4())
        with self.provider.session() as session, session.transaction():
            event = session.events.append(
                event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                source=MEMORY_OPERATION_EVENT_SOURCE,
                actor_id="ai.branespace.agent.fixture",
                payload=memory_operation_intent_payload(**arguments),
            )
        replacement = replace(
            request, operation_id=arguments["operation_id"], intent_event_id=event.id
        )
        with (
            patch.object(steps, "execute", side_effect=AssertionError("DDL under replacement")),
            self.assertRaisesRegex(CoreStorageUnavailable, "earlier operation"),
        ):
            self.provisioner.prepare_initial_layout(replacement)
        self.assert_reserved(request)

    def test_unadmitted_storage_revision_stops_before_ddl(self):
        request, _items, _arguments = self.initial_request()
        changed = OracleMemoryNativeVectorLayoutProvisioner(
            self.owner,
            self.runtime,
            replace(self.revision, revision=2, artifact_digest="f" * 64, binding_digest="e" * 64),
        )
        with (
            patch.object(steps, "execute", side_effect=AssertionError("DDL after storage change")),
            self.assertRaises(CoreStorageUnavailable),
        ):
            changed.prepare_initial_layout(request)
        self.assert_reserved(request)
