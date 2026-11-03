"""Selected native-index facts remain read-only and do not confer DDL authority."""

import unittest
from unittest.mock import patch

from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorIndexCapability
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.relevance.runtime import test_selected_worker as worker
from tests.integration.relevance.runtime.test_selected_planner import SelectedPlannerContract
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class CapabilityContract:
    expected_kinds = ()

    def test_capability_read_requires_live_coherent_snapshot(self):
        with self.provider.session(readonly=True) as session:
            with self.assertRaises(TransactionScopeError):
                session.message_vectors.native_index_capabilities()
            with session.read_snapshot():
                values = session.message_vectors.native_index_capabilities()
                self.assertIs(type(values), tuple)
                self.assertTrue(all(type(value) is NativeVectorIndexCapability for value in values))
                self.assertEqual(
                    tuple(value.index_kind_id for value in values), self.expected_kinds
                )
            with self.assertRaises(TransactionScopeError):
                session.message_vectors.native_index_capabilities()


class SQLiteCapabilityTests(CapabilityContract, SQLiteVectorFixture, unittest.TestCase):
    pass


class PostgreSQLCapabilityTests(CapabilityContract, PostgreSQLVectorFixture):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLCapabilityTests(CapabilityContract, MySQLVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerCapabilityTests(CapabilityContract, SQLServerVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleCapabilityTests(CapabilityContract, OracleVectorFixture, unittest.TestCase):
    expected_kinds = ("oracle.hnsw.float32.cosine.v1",)

    def test_discovery_neither_prepares_layout_nor_adds_privilege_or_intent(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import row
        from branespace.data_layer.oracle.models import native_vector_provisioning
        from branespace.data_layer.oracle.models.native_vector_layout import INDEX_CAPABILITY
        from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges

        def facts():
            with open_connection(self.owner) as connection:
                return tuple(
                    row(connection, statement)["n"]
                    for statement in (
                        "SELECT COUNT(*) AS n FROM user_objects",
                        "SELECT COUNT(*) AS n FROM relevance_native_vector_steps",
                        "SELECT COUNT(*) AS n FROM events",
                    )
                )

        before = facts()
        with (
            patch.object(
                native_vector_provisioning,
                "open_connection",
                side_effect=AssertionError("operator connection forbidden"),
            ),
            self.provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(
                session.message_vectors.native_index_capabilities(), (INDEX_CAPABILITY,)
            )
            require_runtime_privileges(session._connection, self.runtime)
        self.assertEqual(facts(), before)

    def test_unadmitted_version_reports_no_native_recipe(self):
        from branespace.data_layer.oracle.models import message_vectors
        from branespace.data_layer.oracle.models.native_vector_layout import admitted_index_version

        for version in ("19.0.0.0.0", "23.4.0.0.0", "23.26.2.0.0", "26.1.0.0.0", "23", "unknown"):
            self.assertFalse(admitted_index_version(version), version)
        self.assertTrue(admitted_index_version("23.26.3.0.0"))
        with (
            self.provider.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(message_vectors, "admitted_index_version", return_value=False),
        ):
            self.assertEqual(session.message_vectors.native_index_capabilities(), ())


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleCapabilityPlannerTests(unittest.TestCase):
    setUp = worker.OracleSelectedWorkerTests.setUp
    arrange = SelectedPlannerContract.arrange
    message = SelectedPlannerContract.message
    prepare = SelectedPlannerContract.prepare
    route = SelectedPlannerContract.route
    authorize = SelectedPlannerContract.authorize
    complete = SelectedPlannerContract.complete
    require_maintenance = SelectedPlannerContract.require_maintenance

    def test_composition_without_operator_port_receives_no_native_profile(self):
        SelectedPlannerContract.test_ranking_construction_and_revalidation_receive_selected_storage_capabilities(
            self
        )
        self.assertTrue(
            all(not request.storage_index_capabilities for request in self.planner_requests)
        )

    def test_standard_text_model_planner_receives_selected_facts_without_ddl(self):
        from branespace.data_layer.oracle.models.native_vector_provisioning import (
            OracleNativeVectorLayoutProvisioner,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageRevision

        # The regular source keeps all five declarations; model modality selects
        # text. Constructing/capturing the operator port itself performs no DDL.
        revision = CoreStorageRevision(
            self.initialization_identity, 1, "2" * 64, self.initialization_identity.bootstrap_digest
        )
        provisioner = OracleNativeVectorLayoutProvisioner(self.owner, self.runtime, revision)
        prepare = self.prepare
        with (
            patch.object(self, "prepare", lambda: prepare(native_vector_layouts=provisioner)),
            patch.object(provisioner, "prepare_message_layout", side_effect=AssertionError("DDL")),
            patch.object(provisioner, "build_message_index", side_effect=AssertionError("DDL")),
        ):
            SelectedPlannerContract.test_ranking_construction_and_revalidation_receive_selected_storage_capabilities(
                self
            )
        self.assertTrue(
            all(
                tuple(value.index_kind_id for value in request.storage_index_capabilities)
                == ("oracle.hnsw.float32.cosine.v1",)
                for request in self.planner_requests
            )
        )
