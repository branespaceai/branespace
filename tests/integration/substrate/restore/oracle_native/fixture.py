"""Real personal vector preparation followed by closed managed recovery."""

import json
import zipfile
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.oracle.agents.memory.native_provisioning import (
    OracleMemoryNativeVectorLayoutProvisioner,
)
from branespace.data_layer.oracle.database import catalog
from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.runtime.archive import export_core, prepare_replacement
from branespace.data_layer.oracle.runtime.history import OracleHistoryStore
from branespace.data_layer.oracle.runtime.namespace import OracleManagedNamespace
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreAnchorEnrollment, CoreStorageRevision
from tests.integration.memory.revectorization_storage.test_oracle_initial_native import (
    OracleInitialMemoryNativeTests,
)
from tests.integration.relevance.storage.fixture import OracleVectorFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture


class NativeOracleRecoveryFixture(OracleVectorFixture):
    facts = OracleInitialMemoryNativeTests.facts
    initial_request = OracleInitialMemoryNativeTests.initial_request
    retain_initial = OracleInitialMemoryNativeTests.retain_initial

    @classmethod
    def setUpClass(cls):
        pass

    def setUp(self):
        with patch.object(type(self), "addClassCleanup", self.addCleanup):
            OracleVectorFixture.setUpClass.__func__(type(self))
        super().setUp()
        self.operator = self.owner
        # Data Pump stages the complete schema alongside the source tables and
        # indexes. Give only this fixture's disposable owner room for both.
        self.assertIn(self.operator.user, self.created_users)
        with self.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "ALTER USER " + catalog.identifier(self.operator.user) + " QUOTA 512M ON USERS"
            )
        self.revision = CoreStorageRevision(
            self.initialization_identity, 1, "2" * 64, self.initialization_identity.bootstrap_digest
        )
        self.provisioner = OracleMemoryNativeVectorLayoutProvisioner(
            self.operator, self.runtime, self.revision
        )

    def begin_recovery(self):
        identity = self.initialization_identity
        namespace = OracleManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=identity.store_id,
            expected_identity=identity,
        )
        namespace.provision()
        namespace.provision_runtime_access()
        with open_connection(self.operator) as connection:
            tx = OracleUnitOfWork(connection)
            with tx.transaction() as scope:
                history = OracleHistoryStore(connection, tx).enroll_anchor(
                    CoreAnchorEnrollment(identity, str(uuid4()), "8" * 64), scope=scope
                )
            current = catalog.read_catalog(connection)
        installed = json.loads(
            catalog.resources.files("branespace.data_layer.oracle.database")
            .joinpath("fingerprint_profile.json")
            .read_text()
        )
        self.assertEqual(catalog.catalog_profile(current), installed)
        self.history = history
        self.namespace = OracleManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=identity.store_id,
            expected_identity=identity,
            expected_history=history,
        )
        self.departed = self.namespace.drain()
        self.archive_path = self.home / "core.archive"

    def capture(self):
        with (
            self.namespace.capture(expected_history=self.history, departed=self.departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            return export_core(snapshot, self.archive_path)

    def manifest(self):
        with zipfile.ZipFile(self.archive_path) as archive:
            return json.loads(archive.read("manifest.json"))["catalog"].get("native_vectors", [])

    def restore(self, artifact):
        from branespace.data_layer.oracle.database.connection import OracleConnectionOwner

        connections = OracleConnectionOwner(self.runtime)
        self.addCleanup(connections.close)
        proxy = SimpleNamespace(
            identity=self.initialization_identity,
            operator=self.operator,
            runtime=self.runtime,
            revision=None,
            addCleanup=self.addCleanup,
            connection_owner=connections,
        )
        proxy.provider = lambda *args, **kwargs: OracleRestoreFixture.provider(
            proxy, *args, **kwargs
        )
        transition = replace(
            OracleRestoreFixture.transition(proxy, self.history, self.departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with self.namespace.restoration(
            expected_history=self.history, departed=self.departed
        ) as lease:
            with prepare_replacement(
                lease,
                archive_path=self.archive_path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                current = lease.publish_history(transition, scope=scope)
        self.namespace.finish_restoration(transition, current)
        return current
