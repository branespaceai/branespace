"""Actual replacement preserves binding retirement and shared native object custody."""

import os
import unittest
from dataclasses import replace
from importlib import import_module

from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.relevance.native_vectors import test_cleanup as cleanup_tests
from tests.integration.relevance.native_vectors.fixture import NativeMessageVectorFixture
from tests.integration.relevance.native_vectors.test_cleanup import NativeCleanupContract
from tests.integration.substrate.restore.native_vectors.fixture import NativeRecoveryFixture
from tests.integration.substrate.restore.oracle_native.fixture import NativeOracleRecoveryFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE


class CleanupRecoveryContract:
    fixture = NativeMessageVectorFixture.fixture
    prepared_request = NativeMessageVectorFixture.prepared_request
    populated = NativeMessageVectorFixture.populated
    reserve_apply = NativeMessageVectorFixture.reserve_apply
    publish = NativeMessageVectorFixture.publish
    complete_apply = NativeMessageVectorFixture.complete_apply
    promote_native_fixture = NativeMessageVectorFixture.promote_native_fixture
    successor = NativeMessageVectorFixture.successor
    seed = NativeMessageVectorFixture.seed
    retired_native = NativeCleanupContract.retired_native
    retirement_fault = NativeCleanupContract.retirement_fault
    binding_inventory = NativeCleanupContract.binding_inventory

    def arrange_retirement(self):
        provisioners = import_module(self.engine_module + ".models.native_vector_provisioning")
        layouts = import_module(self.engine_module + ".models.native_vector_layout")
        self.index_kind = layouts.INDEX_KIND, layouts.INDEX_DIGEST
        self.provisioner = getattr(provisioners, self.provisioner_name)(
            self.operator, self.runtime, self.revision
        )
        request, retirement, frozen, _abandonment, vectors = self.retired_native()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            base = session.relevance_projections.get(frozen.authorization.base_generation.job_id)
        base_request = replace(
            request,
            job_id=base.job_id,
            authorization_digest=base.authorization_digest,
            acquisition_generation=base.acquisition_generation,
        )
        return request, retirement, vectors, base_request

    def retained_retirement(self, request):
        module = import_module(self.engine_module + ".models.native_vector_provisioning")
        marker = "%s" if self.engine_module.endswith("postgresql") else ":1"
        statement = (
            "SELECT r.job_id,r.request_digest,r.completion_event_id,e.event_type,"
            "e.source,e.actor_id,e.payload_json FROM relevance_native_binding_retirements r "
            "JOIN events e ON e.id=r.completion_event_id WHERE r.job_id=" + marker
        )
        with module.open_connection(self.owner) as connection:
            if self.engine_module.endswith("postgresql"):
                result = connection.execute(statement, (request.job_id,)).fetchall()
            else:
                result = module.read_rows(connection, statement, (request.job_id,))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["event_type"], "kernel.storage.native_vector_binding.retired.v1")
        return result[0]

    def verify_replacement(self, request, base_request, receipt, original_rows, vectors):
        retained = self.retained_retirement(request)
        self.assertEqual(retained["completion_event_id"], receipt.completion_event_id)
        retired_binding = self.binding_inventory(request)
        base_binding = self.binding_inventory(base_request)
        self.assertFalse(retired_binding[0]["ready"])
        self.assertTrue(base_binding[0]["ready"])
        self.assertEqual(len(base_binding[1]), len(vectors))
        self.assertEqual(
            retired_binding[1],
            tuple(row for row in original_rows if row[0] != vectors[0].message_id),
        )
        steps = self.steps(request), self.steps(base_request)
        manifest = self.native_manifest()
        self.assertEqual(len(manifest), 2)
        self.assertTrue(all(item["present"] and item["indexed"] for item in manifest))
        self.begin_recovery()
        artifact = self.capture()
        self.assertEqual(self.manifest(), manifest)
        self.restore(artifact)
        # Restoration retains historical receipts exactly; it does not grant
        # the old personal provisioner authority in the replacement history.
        self.assertEqual(self.native_manifest(), manifest)
        self.assertEqual(self.binding_inventory(request), retired_binding)
        self.assertEqual(self.binding_inventory(base_request), base_binding)
        self.assertEqual((self.steps(request), self.steps(base_request)), steps)
        self.assertEqual(self.retained_retirement(request), retained)

    def test_retired_binding_and_shared_objects_survive_actual_replacement(self):
        request, retirement, vectors, base_request = self.arrange_retirement()
        original_rows = self.binding_inventory(request)[1]
        base_binding = self.binding_inventory(base_request)
        manifest = self.native_manifest()
        receipt = self.provisioner.retire_message_binding(retirement)
        self.assertEqual(self.native_manifest(), manifest)
        self.assertEqual(self.binding_inventory(base_request), base_binding)
        with self.retirement_fault(refuse=True) as calls:
            self.assertEqual(self.provisioner.retire_message_binding(retirement), receipt)
        self.assertEqual(calls, [])
        self.verify_replacement(request, base_request, receipt, original_rows, vectors)

    def test_lost_retirement_reply_keeps_durable_completion_across_actual_replacement(self):
        request, retirement, vectors, base_request = self.arrange_retirement()
        original_rows = self.binding_inventory(request)[1]
        with (
            self.retirement_fault(after=True) as calls,
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self.provisioner.retire_message_binding(retirement)
        self.assertEqual(calls, ["native_commit"])
        state = self.provisioner.inspect_message_retirement(retirement)
        self.assertFalse(state.binding_present)
        self.assertTrue(state.completion_event_id)
        with self.retirement_fault(refuse=True) as calls:
            receipt = self.provisioner.retire_message_binding(retirement, reconcile_only=True)
        self.assertEqual(calls, [])
        self.assertEqual(receipt.completion_event_id, state.completion_event_id)
        self.verify_replacement(request, base_request, receipt, original_rows, vectors)


class PostgreSQLNativeCleanupRecoveryTests(
    CleanupRecoveryContract, NativeRecoveryFixture, unittest.TestCase
):
    engine_module = "branespace.data_layer.postgresql"
    provisioner_name = "PostgreSQLNativeVectorLayoutProvisioner"
    native_manifest = cleanup_tests.PostgreSQLNativeCleanupTests.native_manifest
    steps = cleanup_tests.PostgreSQLNativeCleanupTests.steps


@unittest.skipUnless(
    ORACLE_AVAILABLE and os.environ.get("BRANESPACE_TEST_ORACLE_PUMP_DIRECTORY"),
    "requires disposable Oracle with a Data Pump directory",
)
class OracleNativeCleanupRecoveryTests(
    NativeOracleRecoveryFixture, NativeMessageVectorFixture, unittest.TestCase
):
    engine_module = "branespace.data_layer.oracle"

    def test_archived_space_preserves_published_vectors_after_an_abandoned_successor(self):
        from branespace.data_layer.oracle.agents.composition.provider import (
            OracleConversationProofProvider,
        )
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import rows
        from branespace.data_layer.oracle.models.embedding_spaces import table_name
        from branespace.data_layer.oracle.models.native_vector_layout import (
            INDEX_DIGEST,
            INDEX_KIND,
        )
        from branespace.data_layer.oracle.models.native_vector_provisioning import (
            OracleNativeVectorLayoutProvisioner,
        )
        from branespace.data_layer.oracle.models.native_vector_values import from_native

        self.index_kind = INDEX_KIND, INDEX_DIGEST
        self.provisioner = OracleNativeVectorLayoutProvisioner(
            self.operator, self.runtime, self.revision
        )
        request, retirement, frozen, _, vectors = NativeCleanupContract.retired_native(self)
        self.assertIsNone(self.provisioner.retire_message_binding(retirement, reconcile_only=True))
        self.assertIsNone(self.provisioner.inspect_message_retirement(retirement))
        table = table_name(request.vector_space)

        def retained():
            with open_connection(self.operator) as connection:
                data = rows(connection, f'SELECT message_id, vector_data FROM "{table}"')
            return {item["message_id"]: from_native(item["vector_data"]) for item in data}

        expected = {item.message_id: item.vector_f32le for item in vectors}
        self.assertEqual(retained(), expected)
        self.begin_recovery()
        artifact = self.capture()
        (space,) = self.manifest()
        self.assertEqual(
            (space["family"], space["table"], space["indexed"]), ("message-space", table, True)
        )
        current = self.restore(artifact)
        self.assertEqual(retained(), expected)
        provider = OracleConversationProofProvider(
            self.runtime, self.initialization_identity.store_id, expected_history=current
        )
        self.addCleanup(provider.close)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(request.job_id), frozen)
            self.assertTrue(session.message_vectors.read_page(job_id=frozen.base_generation.job_id))

    def retire_fixture_job(self, job_id):
        # The recovery fixture owns full schema teardown. Never mutate old
        # personal state once its general recovery history has been replaced.
        if not hasattr(self, "history"):
            return NativeMessageVectorFixture.retire_fixture_job(self, job_id)
