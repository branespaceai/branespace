"""Disposable current-schema recovery; no canonical recovery profile is repinned."""

import struct
import unittest
from contextlib import ExitStack
from dataclasses import replace

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.message_vectors import (
    MessageLexicalTerm,
    MessageVectorSearch,
    MessageVectorStorageError,
)
from tests.integration.relevance.native_vectors.fixture import NativeMessageVectorFixture
from tests.integration.substrate.restore.oracle import test_personal_backup as personal_cases


@unittest.skipUnless(
    personal_cases.NATIVE_AVAILABLE, "requires disposable Oracle and Data Pump directory"
)
class OracleVectorArchiveTests(unittest.TestCase):
    select = personal_cases.OraclePersonalBackupTests.select
    create = personal_cases.OraclePersonalBackupTests.create
    prepare = personal_cases.OraclePersonalRestoreTests.prepare
    apply = personal_cases.OraclePersonalRestoreTests.apply

    def setUp(self):
        personal_cases.OraclePersonalBackupTests.setUp(self)
        self.revision = self.selected.binding.admitted_revision
        # Retire fixture Jobs while the restored runtime is still live. The
        # personal schema is independently disposed by its original fixture.
        self._vector_runtimes = self.enterContext(ExitStack())
        self._vector_jobs = self.enterContext(ExitStack())

    def _publish_vectors(self, provider):
        from branespace.app.services.agents.conversations.messages.storage import registry_for
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.oracle.models.native_vector_layout import (
            INDEX_DIGEST,
            INDEX_KIND,
        )
        from branespace.data_layer.oracle.models.native_vector_provisioning import (
            OracleNativeVectorLayoutProvisioner,
        )
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from branespace.kernel.services.branes.resource_ownership import record_resource_ownership

        native = NativeMessageVectorFixture()
        native.provider = provider
        native.index_kind = INDEX_KIND, INDEX_DIGEST
        native.provisioner = OracleNativeVectorLayoutProvisioner(
            self.operator, self.runtime, self.revision
        )
        native.addCleanup = lambda cleanup, *args: self._vector_jobs.callback(
            self._retire_vector_job, native, cleanup, *args
        )
        expected = []
        for dimensions in (3, 1536, 8192):
            request, vectors, conversation = native.prepared_request(dimensions=dimensions, count=1)
            # This generic vector fixture creates canonical message content but
            # has no personal owner. Native archive admission requires the same
            # exact private ownership graph as ordinary conversation creation.
            with provider.session() as session, session.transaction() as scope:
                identity = initialize_local_identity_in_session(session, scope=scope)
                record_resource_ownership(
                    registry=registry_for(session),
                    ownership=session.ownership,
                    transaction_scope=scope,
                    principal_scope=PrincipalScope(
                        identity.principal_id, identity.private_space_id
                    ),
                    resource_id=conversation,
                    actor_id=identity.principal_id,
                )
            native.provisioner.prepare_message_layout(request)
            bits = [0x3F800000, 0x80000000, 0x00000001] + [0] * (dimensions - 3)
            vector = replace(
                vectors[0],
                vector_f32le=struct.pack(f"<{dimensions}I", *bits),
                lexical_terms=(MessageLexicalTerm("u:" + "a" * 24, 2),),
            )
            native.publish(request, (vector,))
            native.complete_apply(request)
            parent = native.promote_native_fixture(request)
            expected.append((request, parent, vector))
        return native, tuple(expected)

    def _retire_vector_job(self, native, cleanup, *args):
        # Backup enrollment and replacement may both retire the earlier pin.
        selected = select_core_storage(self.home, vault=self.vault)
        try:
            native.provider = selected.conversation_storage()
            cleanup(*args)
        finally:
            selected.close()

    def _assert_native_search(self, provider, history, expected):
        for position, (request, parent, vector) in enumerate(expected):
            query = MessageVectorSearch(
                parent.as_promoted_base_generation(),
                parent.authorization_digest,
                request.vector_space,
                vector.vector_f32le,
                1,
            )
            with provider.projection_query_session(
                generation=query.generation,
                authorization_digest=query.authorization_digest,
                vector_space=query.vector_space,
                expected_history=history,
            ) as session:
                if position != len(expected) - 1:
                    # A later promotion supersedes the previous source view.
                    # Its immutable payload remains readable, but it cannot
                    # nominate candidates as a current serving generation.
                    with self.assertRaises(MessageVectorStorageError):
                        session.message_vectors.search_native(query)
                    continue
                candidates = session.message_vectors.search_native(query)
                self.assertEqual(tuple(c.message_id for c in candidates), (vector.message_id,))
                self.assertEqual(
                    session.message_vectors.read_candidates(
                        job_id=request.job_id,
                        vector_space=request.vector_space,
                        candidates=candidates,
                    ),
                    (vector,),
                )

    def test_exact_vectors_and_lexical_terms_survive_native_replacement(self):
        from branespace.data_layer.oracle.database.catalog import identifier

        # This case retains three distinct native index scopes. The original
        # 64 MiB fixture quota failed with ORA-01536 under ORA-51906 before
        # export; raise only this disposable owner's tablespace quota.
        self.assertEqual(self.operator.user, self.native.owner.user)
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute("ALTER USER " + identifier(self.operator.user) + " QUOTA 128M ON USERS")
        provider = self.selected.conversation_storage()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(None)
        native, expected = self._publish_vectors(provider)
        self._assert_native_search(provider, history, expected)
        backup = self.create()
        self.assertEqual(backup.objects.reference_count, 0)
        provider = self.select().conversation_storage()
        native.provider = provider
        with provider.session() as session, session.transaction():
            # Actual derived payload loss also cascades to the native slots.
            # The source graph and canonical operation receipts remain intact.
            with session._connection.cursor() as cursor:
                cursor.execute("DELETE FROM relevance_vector_payloads")
                cursor.execute("SELECT COUNT(*) FROM relevance_artifact_terms")
                self.assertEqual(cursor.fetchone()[0], 0)
            newer = session.events.append(
                event_type="test.vector.archive.newer", source="test", actor_id=None, payload={}
            )
        prepared = self.prepare()
        self.assertEqual(prepared.phase, "prepared")
        finished = self.apply(prepared)
        self.assertEqual(finished.phase, "settled")
        self.assertNotEqual(finished.admission.history_id, history.history_id)
        current = select_core_storage(self.home, vault=self.vault)
        self._vector_runtimes.callback(current.close)
        restored = current.conversation_storage()
        native.provider = restored
        with restored.session() as session, session.read_snapshot():
            for request, _, vector in expected:
                self.assertEqual(
                    session.message_vectors.read_page(job_id=request.job_id), (vector,)
                )
            self.assertIsNone(session.events.get_event(newer.id))
        self._assert_native_search(restored, finished.admission, expected)
        with self.assertRaises(CoreStorageUnavailable), provider.session():
            self.fail("Pre-restoration history reopened.")

    def test_vector_catalog_drift_is_rejected_before_replacement(self):
        from branespace.data_layer.oracle.database.catalog import identifier, require_catalog
        from branespace.data_layer.oracle.database.connection import open_connection

        with open_connection(self.operator) as connection, connection.cursor() as cursor:
            require_catalog(connection)
            cursor.execute("ALTER TABLE relevance_vector_payloads ADD unadmitted VECTOR(3,FLOAT32)")
            # DDL invalidates dependent triggers; restore their valid status so
            # this check reaches the exact catalog comparison.
            cursor.execute(
                "SELECT object_name FROM user_objects WHERE object_type='TRIGGER' AND status='INVALID'"
            )
            for (name,) in cursor.fetchall():
                cursor.execute("ALTER TRIGGER " + identifier(name) + " COMPILE")
            with self.assertRaisesRegex(CoreStorageUnavailable, "admitted recovery profile"):
                require_catalog(connection)

    def test_unsupported_vector_format_cannot_enter_a_recovery_profile(self):
        from branespace.data_layer.oracle.database.catalog import read_catalog
        from branespace.data_layer.oracle.database.connection import open_connection

        with open_connection(self.operator) as connection, connection.cursor() as cursor:
            cursor.execute("ALTER TABLE relevance_vector_payloads ADD unadmitted VECTOR(3,FLOAT64)")
            with self.assertRaisesRegex(CoreStorageUnavailable, "vector representation"):
                read_catalog(connection)
