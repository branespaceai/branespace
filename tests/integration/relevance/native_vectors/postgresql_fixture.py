"""Disposable personal PostgreSQL namespace with separate owner/runtime roles."""

import os
import secrets
import tempfile
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from psycopg import Error, sql

from branespace.data_layer.postgresql.agents.composition.provider import (
    PostgreSQLConversationProofProvider,
)
from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLConnectionOwner,
    PostgreSQLDestination,
    open_connection,
)
from branespace.data_layer.postgresql.models.native_vector_layout import INDEX_DIGEST, INDEX_KIND
from branespace.data_layer.postgresql.models.native_vector_provisioning import (
    PostgreSQLNativeVectorLayoutProvisioner,
)
from branespace.data_layer.postgresql.runtime.personal import PostgreSQLPersonalCoreStorageBootstrap
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStoreIdentity
from tests.integration.relevance.native_vectors.fixture import NativeMessageVectorFixture


class NativePostgreSQLVectorFixture(NativeMessageVectorFixture):
    def setUp(self):
        settings_path = os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
        if not settings_path:
            self.skipTest("Disposable PostgreSQL environment required.")
        settings = dict(
            line.split("=", 1)
            for line in Path(settings_path).read_text().splitlines()
            if "=" in line
        )
        self.owner = PostgreSQLDestination(
            "127.0.0.1",
            int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            settings["POSTGRES_DB"],
            settings["POSTGRES_USER"],
            "native_test_" + uuid4().hex,
            lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.initialization_identity = CoreStoreIdentity(
            *(str(uuid4()) for _ in range(3)), "1" * 64
        )
        self.role = "native_runtime_" + uuid4().hex
        password = secrets.token_urlsafe(32)
        self.runtime = replace(self.owner, user=self.role, password=lambda: password)
        with open_connection(self.owner, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(self.role), sql.Literal(password)
                )
            )
        self.addCleanup(self._cleanup, self.owner, self.role)
        PostgreSQLPersonalCoreStorageBootstrap(self.owner, self.runtime).initialize(
            self.initialization_identity
        )
        self.revision = CoreStorageRevision(
            self.initialization_identity, 1, "2" * 64, self.initialization_identity.bootstrap_digest
        )
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.connections = PostgreSQLConnectionOwner(self.runtime, expected_revision=self.revision)
        self.addCleanup(self.connections.close)
        self.provider = PostgreSQLConversationProofProvider(
            self.runtime,
            self.initialization_identity.store_id,
            expected_revision=self.revision,
            connection_owner=self.connections,
        )
        self.native_error = Error
        self.index_kind = (INDEX_KIND, INDEX_DIGEST)
        self.provisioner = PostgreSQLNativeVectorLayoutProvisioner(
            self.owner, self.runtime, self.revision
        )

    def _cleanup(self, owner, role):
        with open_connection(owner, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(owner.namespace))
            )
            connection.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))

    def steps(self, request):
        with open_connection(self.owner) as connection:
            return connection.execute(
                "SELECT step,intent_event_id,completion_event_id FROM relevance_native_vector_steps "
                "WHERE job_id=%s ORDER BY step",
                (request.job_id,),
            ).fetchall()
