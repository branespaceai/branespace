"""Closed recovery retains retirement history without resurrecting native objects."""

import unittest
from importlib import import_module

from tests.integration.relevance.native_vectors import test_cleanup as cleanup_tests
from tests.integration.relevance.native_vectors.fixture import NativeMessageVectorFixture
from tests.integration.relevance.native_vectors.test_cleanup import NativeCleanupContract
from tests.integration.substrate.restore.native_vectors.fixture import NativeRecoveryFixture
from tests.integration.substrate.restore.oracle_native.fixture import NativeOracleRecoveryFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


class CleanupRecoveryContract:
    fixture = NativeMessageVectorFixture.fixture
    prepared_request = NativeMessageVectorFixture.prepared_request
    populated = NativeMessageVectorFixture.populated
    publish = NativeMessageVectorFixture.publish
    promote_native_fixture = NativeMessageVectorFixture.promote_native_fixture
    retired_native = NativeCleanupContract.retired_native
    drop_fault = NativeCleanupContract.drop_fault

    def arrange_retirement(self):
        provisioners = import_module(self.engine_module + ".models.native_vector_provisioning")
        layouts = import_module(self.engine_module + ".models.native_vector_layout")
        self.index_kind = layouts.INDEX_KIND, layouts.INDEX_DIGEST
        self.provisioner = getattr(provisioners, self.provisioner_name)(
            self.operator, self.runtime, self.revision
        )
        return self.retired_native()

    def test_retired_native_layout_stays_absent_after_actual_replacement(self):
        request, retirement, *_ = self.arrange_retirement()
        receipt = self.provisioner.retire_message_layout(retirement)
        retained = self.steps(request)
        self.begin_recovery()
        artifact = self.capture()
        manifest = self.manifest()
        self.assertEqual(len(manifest), 1)
        self.assertFalse(manifest[0]["present"])
        self.restore(artifact)
        self.assertEqual(self.native_manifest(), manifest)
        self.assertEqual(self.steps(request), retained)
        self.assertEqual(
            next(item for item in retained if item["step"] == "retire")["completion_event_id"],
            receipt.completion_event_id,
        )

    def test_lost_retirement_reply_stays_unsettled_after_actual_replacement(self):
        request, retirement, *_ = self.arrange_retirement()
        with (
            self.drop_fault(after=True),
            self.assertRaisesRegex(RuntimeError, "Synthetic lost DROP"),
        ):
            self.provisioner.retire_message_layout(retirement)
        retained = self.steps(request)
        self.assertIsNone(
            next(item for item in retained if item["step"] == "retire")["completion_event_id"]
        )
        self.begin_recovery()
        artifact = self.capture()
        self.assertFalse(self.manifest()[0]["present"])
        self.restore(artifact)
        self.assertEqual(self.steps(request), retained)
        self.assertFalse(self.native_manifest()[0]["present"])


class PostgreSQLNativeCleanupRecoveryTests(
    CleanupRecoveryContract, NativeRecoveryFixture, unittest.TestCase
):
    engine_module = "branespace.data_layer.postgresql"
    provisioner_name = "PostgreSQLNativeVectorLayoutProvisioner"
    native_manifest = cleanup_tests.PostgreSQLNativeCleanupTests.native_manifest
    steps = cleanup_tests.PostgreSQLNativeCleanupTests.steps


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeCleanupRecoveryTests(
    CleanupRecoveryContract, NativeOracleRecoveryFixture, unittest.TestCase
):
    engine_module = "branespace.data_layer.oracle"
    provisioner_name = "OracleNativeVectorLayoutProvisioner"
    native_manifest = cleanup_tests.OracleNativeCleanupTests.native_manifest
    steps = cleanup_tests.OracleNativeCleanupTests.steps

    def retire_fixture_job(self, job_id):
        # The recovery fixture owns full schema teardown. Never mutate old
        # personal state once its general recovery history has been replaced.
        if not hasattr(self, "history"):
            return NativeMessageVectorFixture.retire_fixture_job(self, job_id)
