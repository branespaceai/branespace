"""Online preparation through the trusted adapter against disposable Oracle."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorLayoutOutcomeUnknown,
    NativeVectorLayoutPreconditionUnavailable,
    NativeVectorLayoutUnavailable,
)
from tests.integration.relevance.maintenance._fixtures import NOW
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.integration.relevance.storage.test_message_vectors import (
    vector_space,
)
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

if ORACLE_AVAILABLE:
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.locks import session_lock
    from branespace.data_layer.oracle.database.statements import execute, row, rows
    from branespace.data_layer.oracle.models import native_vector_provisioning as provisioning
    from branespace.data_layer.oracle.models.native_vector_catalog import inspect_layout
    from branespace.data_layer.oracle.models.native_vector_layout import (
        create_layout_sql,
        layout_name,
    )
    from branespace.data_layer.oracle.models.native_vector_publication import binding
    from branespace.data_layer.oracle.models.native_vector_values import from_native, to_native
    from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleVectorProvisioningTests(NativeOracleVectorFixture, unittest.TestCase):
    def lose_ack(self, request, prefix):
        def execute_then_lose(connection, statement):
            result = execute(connection, statement)
            if statement.startswith(prefix):
                raise TimeoutError("synthetic lost acknowledgement")
            return result

        with (
            patch.object(provisioning, "execute_ddl", side_effect=execute_then_lose),
            self.assertRaises(NativeVectorLayoutOutcomeUnknown) as raised,
        ):
            self.provisioner.prepare_message_layout(request)
        self.assertIsInstance(raised.exception.__cause__, TimeoutError)

    def test_unadmitted_version_refuses_before_layout_or_intent(self):
        request, _, _ = self.prepared_request()
        with (
            patch.object(provisioning, "admitted_index_version", return_value=False),
            patch.object(provisioning, "execute", side_effect=AssertionError("DDL forbidden")),
            self.assertRaises(NativeVectorLayoutUnavailable),
        ):
            self.provisioner.prepare_message_layout(request)
        self.assertFalse(self.steps(request))
        with open_connection(self.owner) as connection:
            self.assertFalse(inspect_layout(connection, request))

    def test_exact_layout_is_reinspectable_and_runtime_has_no_ddl_or_journal_authority(self):
        request, _, _ = self.prepared_request()
        receipt = self.provisioner.prepare_message_layout(request)
        with patch.object(provisioning, "execute", side_effect=AssertionError("DDL repeated")):
            self.assertEqual(receipt, self.provisioner.prepare_message_layout(request))
        self.assertEqual(2, len(self.steps(request)))
        self.assertTrue(all(item["completion_event_id"] for item in self.steps(request)))
        with open_connection(self.owner) as connection:
            self.assertTrue(inspect_layout(connection, request))
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
            for statement, code in (
                ('CREATE TABLE "BRANE_UNAUTHORIZED_TEST"(id NUMBER)', 1031),
                (
                    "DELETE FROM relevance_native_vector_steps WHERE job_id='"
                    + request.job_id
                    + "'",
                    41900,
                ),
                (
                    "DELETE FROM relevance_native_vector_layouts WHERE job_id='"
                    + request.job_id
                    + "'",
                    41900,
                ),
            ):
                with self.assertRaises(self.native_error) as error:
                    execute(connection, statement)
                self.assertEqual(code, error.exception.args[0].code)
            connection.rollback()

    def test_distinct_dimensions_and_equal_width_models_get_separate_native_tables(self):
        spaces = (
            vector_space(768),
            vector_space(1536),
            replace(
                vector_space(1536),
                payload={**vector_space(1536).payload, "model_id": "synthetic-other-model"},
            ),
        )
        requests = []
        for space in spaces:
            request, _, _ = self.prepared_request(space=space)
            requests.append(request)
            self.provisioner.prepare_message_layout(request)
            self.retire_fixture_job(request.job_id)
        self.assertEqual(3, len({layout_name(item.job_id) for item in requests}))
        with open_connection(self.owner) as connection:
            for request in requests:
                self.assertTrue(inspect_layout(connection, request))

    def test_lost_table_acknowledgement_reconciles_catalog_without_repeating_create(self):
        request, _, _ = self.prepared_request()
        self.lose_ack(request, "CREATE TABLE")
        self.assertIsNone(self.steps(request)[0]["completion_event_id"])
        statements = []

        def capture(connection, statement):
            statements.append(statement)
            return execute(connection, statement)

        with patch.object(provisioning, "execute_ddl", side_effect=capture):
            self.provisioner.prepare_message_layout(request)
        self.assertEqual(1, len(statements))
        self.assertTrue(statements[0].startswith("GRANT SELECT, INSERT, DELETE"))

    def test_lost_grant_acknowledgement_reconciles_without_repeating_any_ddl(self):
        request, _, _ = self.prepared_request()
        self.lose_ack(request, "GRANT ")
        with patch.object(provisioning, "execute_ddl", side_effect=AssertionError("DDL repeated")):
            self.provisioner.prepare_message_layout(request)

    def test_partial_grants_without_an_entered_grant_step_are_not_adopted(self):
        request, _, _ = self.prepared_request()
        self.lose_ack(request, "CREATE TABLE")
        with open_connection(self.owner) as connection:
            execute(
                connection,
                f'GRANT SELECT ON "{layout_name(request.job_id)}" TO "{self.runtime.user}"',
            )
        with self.assertRaisesRegex(NativeVectorLayoutUnavailable, "catalog differs"):
            self.provisioner.prepare_message_layout(request)
        self.assertEqual(["table"], [step["step"] for step in self.steps(request)])

    def test_absent_object_after_entered_step_is_unresolved_and_never_replayed(self):
        request, _, _ = self.prepared_request()
        with (
            patch.object(provisioning, "execute", side_effect=TimeoutError("synthetic timeout")),
            self.assertRaises((TimeoutError, ConversationStorageError)),
        ):
            self.provisioner.prepare_message_layout(request)
        with (
            patch.object(provisioning, "execute", side_effect=AssertionError("DDL repeated")),
            self.assertRaisesRegex(NativeVectorLayoutUnavailable, "outcome is unresolved"),
        ):
            self.provisioner.prepare_message_layout(request)
        self.assertEqual(1, len(self.steps(request)))
        self.assertIsNone(self.steps(request)[0]["completion_event_id"])

    def test_existing_name_without_intent_cannot_be_adopted(self):
        request, _, _ = self.prepared_request()
        with open_connection(self.owner) as connection:
            execute(connection, create_layout_sql(request))
        with self.assertRaisesRegex(NativeVectorLayoutUnavailable, "no retained intent"):
            self.provisioner.prepare_message_layout(request)
        self.assertFalse(self.steps(request))

    def test_catalog_dimension_or_foreign_key_change_is_not_recovered_as_success(self):
        for corrupt in ("dimensions", "foreign_key"):
            with self.subTest(corrupt=corrupt):
                request, _, _ = self.prepared_request()
                self.lose_ack(request, "CREATE TABLE")
                table = layout_name(request.job_id)
                with open_connection(self.owner) as connection:
                    if corrupt == "dimensions":
                        execute(connection, f'DROP TABLE "{table}" PURGE')
                        execute(
                            connection,
                            create_layout_sql(request).replace("VECTOR(768,", "VECTOR(769,"),
                        )
                    else:
                        execute(connection, f'ALTER TABLE "{table}" DISABLE CONSTRAINT "{table}_F"')
                with self.assertRaisesRegex(NativeVectorLayoutUnavailable, "catalog differs"):
                    self.provisioner.prepare_message_layout(request)
                self.assertIsNone(self.steps(request)[0]["completion_event_id"])
                self.retire_fixture_job(request.job_id)

    def test_hnsw_or_different_space_or_history_does_not_enter_ddl(self):
        request, _, _ = self.prepared_request(native=False)
        with self.assertRaisesRegex(NativeVectorLayoutUnavailable, "differs from its Job"):
            self.provisioner.prepare_message_layout(request)
        self.assertFalse(self.steps(request))
        self.retire_fixture_job(request.job_id)
        request, _, _ = self.prepared_request()
        with self.assertRaisesRegex(NativeVectorLayoutUnavailable, "differs from its Job"):
            self.provisioner.prepare_message_layout(
                replace(request, vector_space=vector_space(1536))
            )
        other = replace(
            self.revision, identity=replace(self.initialization_identity, history_id=str(uuid4()))
        )
        wrong_history = provisioning.OracleNativeVectorLayoutProvisioner(
            self.owner, self.runtime, other
        )
        with self.assertRaises(CoreStorageUnavailable):
            wrong_history.prepare_message_layout(request)
        self.assertFalse(self.steps(request))

    def test_global_maintenance_and_another_provisioner_are_excluded_but_writes_continue(self):
        request, _, _ = self.prepared_request()
        concurrent = []

        def during_ddl(connection, statement):
            with open_connection(self.owner) as other:
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    session_lock(other, self.owner.namespace, "initialization"),
                ):
                    self.fail("general maintenance overlapped online DDL")
                slot = binding(other, request.job_id)
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    session_lock(other, self.owner.namespace, f"vector-slot:{slot['scope_digest']}:{slot['slot']}"),
                ):
                    self.fail("another owner overlapped the exact object")
            with self.provider.session() as session, session.transaction():
                concurrent.append(
                    session.events.append(
                        event_type="test.vector.concurrent_writer",
                        source="test.vector",
                        actor_id=None,
                        payload={"layout_job_id": request.job_id},
                    ).id
                )
            return execute(connection, statement)

        with patch.object(provisioning, "execute_ddl", side_effect=during_ddl):
            self.provisioner.prepare_message_layout(request)
        self.assertEqual(2, len(concurrent))
        with (
            open_connection(self.owner) as other,
            session_lock(other, self.owner.namespace, "initialization"),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.provisioner.prepare_message_layout(request)

    def test_online_index_preparation_during_run_receipt_checkout_keeps_the_request(self):
        from branespace.app.services.governance.local_access.command_idempotency import (
            read_command_idempotency,
            reserve_command_idempotency,
        )
        from branespace.data_layer.oracle.database.connection import OracleConnectionOwner
        from branespace.kernel.domain.governance.command_idempotency import (
            CommandIdempotencyReservationState,
            CommandIdempotencyScope,
            command_idempotency_request_digest,
        )

        request, _, _ = self.prepared_request()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        owner = OracleConnectionOwner(
            self.runtime, expected_revision=self.revision, expected_history=history
        )
        self.addCleanup(owner.close)
        selected = replace(
            self.provider, connection_owner=owner, expected_revision=self.revision, expected_history=history
        )
        scope = CommandIdempotencyScope(
            command_name="agent.run.invoke", command_origin="http.local",
            authority_scope="test.principal", capability_name="agent.run",
        )
        key = str(uuid4())
        audit = owner._audit_transport

        def overlap(connection):
            audit(connection)
            # A background Job finishes its own layout after the receipt connection
            # has been audited, before the pool hands it to the foreground writer.
            try:
                worker.submit(self.provisioner.prepare_message_layout, request).result(timeout=20)
            except NativeVectorLayoutPreconditionUnavailable:
                # Even an unavailable vector pool must leave foreground writes usable.
                self.assertFalse(self.steps(request))

        with (
            ThreadPoolExecutor(max_workers=1) as worker,
            patch.object(owner, "_audit_transport", side_effect=overlap) as opened,
        ):
            reserved = reserve_command_idempotency(
                scope=scope, idempotency_key=key,
                request_digest=command_idempotency_request_digest(scope=scope, payload={}),
                now="2026-09-04T12:00:00Z", expires_at="2026-09-05T12:00:00Z",
                selected_provider_id=None, invocation_id=None,
                storage_provider=selected, expected_history=history,
            )
        opened.assert_called_once()
        self.assertEqual(reserved.state, CommandIdempotencyReservationState.RESERVED)
        self.assertEqual(
            read_command_idempotency(scope=scope, idempotency_key=key, storage_provider=selected),
            reserved.record,
        )

    def test_acquisition_changed_during_ddl_leaves_intent_for_current_owner(self):
        request, _, _ = self.prepared_request()
        updated = []

        def change_owner(connection, statement):
            result = execute(connection, statement)
            with self.provider.session() as session, session.transaction():
                record = session.relevance_projections.get(request.job_id)
                updated.append(
                    session.relevance_projections.acquire(
                        job_id=record.job_id,
                        authorization_digest=record.authorization_digest,
                        expected_lifecycle_state=record.lifecycle_state,
                        expected_acquisition_generation=record.acquisition_generation,
                        now=NOW,
                    )
                )
            return result

        with (
            patch.object(provisioning, "execute", side_effect=change_owner),
            self.assertRaisesRegex(NativeVectorLayoutUnavailable, "differs from its Job"),
        ):
            self.provisioner.prepare_message_layout(request)
        self.assertIsNone(self.steps(request)[0]["completion_event_id"])
        self.provisioner.prepare_message_layout(
            replace(request, acquisition_generation=updated[0].acquisition_generation)
        )

    def test_unprepared_native_publication_rolls_back_without_ddl(self):
        request, vectors, _ = self.prepared_request()
        with self.provider.session() as session, session.transaction() as scope:
            with self.assertRaisesRegex(MessageVectorStorageError, "not prepared"):
                session.message_vectors.publish(
                    job_id=request.job_id,
                    vector_space=request.vector_space,
                    vectors=vectors,
                    scope=scope,
                )
            self.assertIsNone(
                row(
                    session._connection,
                    "SELECT 1 FROM relevance_vector_generations WHERE job_id=:id",
                    {"id": request.job_id},
                )
            )
        self.assertFalse(self.steps(request))
        with open_connection(self.owner) as connection:
            self.assertFalse(inspect_layout(connection, request))

    def test_publication_rollback_native_keys_and_source_deletion_remain_one_transaction(self):
        request, vectors, _ = self.prepared_request()
        self.provisioner.prepare_message_layout(request)
        table = layout_name(request.job_id)
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.message_vectors.publish(
                job_id=request.job_id,
                vector_space=request.vector_space,
                vectors=vectors,
                scope=scope,
            )
            self.assertEqual(
                2, row(session._connection, f'SELECT COUNT(*) AS n FROM "{table}"')["n"]
            )
            raise RuntimeError("rollback")
        with open_connection(self.owner) as connection:
            self.assertEqual(0, row(connection, f'SELECT COUNT(*) AS n FROM "{table}"')["n"])
            self.assertEqual(
                0,
                row(
                    connection,
                    "SELECT COUNT(*) AS n FROM relevance_message_vectors WHERE job_id=:id",
                    {"id": request.job_id},
                )["n"],
            )
        self.publish(request, vectors)
        self.publish(request, vectors)
        with open_connection(self.owner) as connection:
            retained = rows(
                connection, f'SELECT message_id,vector_data FROM "{table}" ORDER BY message_id'
            )
            self.assertEqual(
                {item.message_id: item.vector_f32le for item in vectors},
                {item["message_id"]: from_native(item["vector_data"]) for item in retained},
            )
            for job_id, message_id, code in (
                (str(uuid4()), str(uuid4()), 2290),
                (request.job_id, str(uuid4()), 2291),
            ):
                with self.assertRaises(self.native_error) as error:
                    execute(
                        connection,
                        f'INSERT INTO "{table}" VALUES (:j,:m,:v)',
                        {
                            "j": job_id,
                            "m": message_id,
                            "v": to_native(vectors[0].vector_f32le),
                        },
                    )
                self.assertEqual(code, error.exception.args[0].code)
            connection.rollback()
        with self.provider.session() as session, session.transaction() as scope:
            session.structured_content.remove_references(
                brane_id=vectors[0].message_id, scope=scope
            )
            self.assertEqual(
                1, row(session._connection, f'SELECT COUNT(*) AS n FROM "{table}"')["n"]
            )
        with open_connection(self.owner) as connection:
            self.assertEqual(1, row(connection, f'SELECT COUNT(*) AS n FROM "{table}"')["n"])

    def test_late_native_publication_failure_rolls_back_base_rows_even_when_caught(self):
        request, vectors, _ = self.prepared_request()
        self.provisioner.prepare_message_layout(request)
        from branespace.data_layer.oracle.models import native_vector_publication

        with self.provider.session() as session, session.transaction() as scope:
            with (
                patch.object(
                    native_vector_publication,
                    "execute",
                    side_effect=RuntimeError("late publication"),
                ),
                self.assertRaisesRegex(RuntimeError, "late publication"),
            ):
                session.message_vectors.publish(
                    job_id=request.job_id,
                    vector_space=request.vector_space,
                    vectors=vectors,
                    scope=scope,
                )
            self.assertIsNone(
                row(
                    session._connection,
                    "SELECT 1 FROM relevance_vector_generations WHERE job_id=:id",
                    {"id": request.job_id},
                )
            )
        self.publish(request, vectors)
