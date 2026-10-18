"""Disposable current-schema recovery; no canonical recovery profile is repinned."""

import json
import struct
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionJobAuthorization,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.message_vectors import MessageLexicalTerm, MessageVector
from tests.integration.relevance.maintenance._fixtures import NOW
from tests.integration.relevance.storage.test_message_vectors import job_metadata, vector_space
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture


class OracleVectorArchiveTests(OracleRestoreFixture):
    def setUp(self):
        super().setUp()
        from branespace.data_layer.oracle.database import catalog
        from branespace.data_layer.oracle.database.connection import open_connection

        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        profile = self.home / "profile"
        profile.mkdir()
        with open_connection(self.operator) as connection:
            expected = catalog.catalog_profile(catalog.read_catalog(connection))
        (profile / "fingerprint_profile.json").write_text(json.dumps(expected))
        real_files = catalog.resources.files
        # Pin only this freshly constructed disposable schema. Subsequent
        # inspections still compare exact catalog and migration digests. The
        # bundled qualification profile remains unchanged and is not bypassed
        # in application code.
        self.enterContext(
            patch.object(
                catalog.resources,
                "files",
                side_effect=lambda package: (
                    profile
                    if package == "branespace.data_layer.oracle.database"
                    else real_files(package)
                ),
            )
        )

    def _publish_vectors(self, provider):
        from branespace.app.services.agents.conversations.messages.message_graph import (
            prepare_text_blocks_content,
            record_message_graph_in_current_transaction,
        )
        from branespace.app.services.agents.conversations.messages.storage import registry_for
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from branespace.kernel.services.branes.local_identity import LocalIdentityBootstrap
        from branespace.kernel.services.branes.resource_ownership import record_resource_ownership

        expected = []
        with provider.session() as session, session.transaction() as scope:
            registry = registry_for(session)
            identity = LocalIdentityBootstrap(
                identities=session.local_identity,
                registry=registry,
                events=session.events,
                transactions=session.transactions,
            ).ensure_in_current_transaction(scope=scope)
            conversation = registry.create_brane_in_current_transaction(
                scope=scope, brane_type="core.conversation", actor_id=None
            ).id
            record_resource_ownership(
                registry=registry,
                ownership=session.ownership,
                transaction_scope=scope,
                principal_scope=PrincipalScope(identity.principal_id, identity.private_space_id),
                resource_id=conversation,
                actor_id=identity.principal_id,
            )
            for dimensions in (3, 1536, 8192):
                content = prepare_text_blocks_content((f"Synthetic archive source {dimensions}",))
                message = record_message_graph_in_current_transaction(
                    registry=registry,
                    scope=scope,
                    conversation_id=conversation,
                    content=content,
                    content_store=session.structured_content,
                    actor_id=None,
                )
                session.events.append(
                    event_type="kernel.conversation.turn.accepted",
                    source="kernel.conversation.runtime",
                    actor_id=None,
                    payload={
                        "conversation_id": conversation,
                        "turn_id": str(uuid4()),
                        "submitted_message_id": message.message_id,
                        "submitted_content_object_id": content.object_id.value,
                    },
                )
                space = vector_space(dimensions)
                metadata = job_metadata(space)
                job = session.runtime.create_job(
                    job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=metadata.payload
                )
                coordination = session.relevance_projections.create(
                    scope=scope,
                    authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                        job_id=job.id, metadata=metadata
                    ),
                    target_corpus_revision=3,
                    now=NOW,
                )
                bits = [0x3F800000, 0x80000000, 0x00000001] + [0] * (dimensions - 3)
                vector = MessageVector(
                    message.message_id,
                    content.object_id,
                    struct.pack(f"<{dimensions}I", *bits),
                    (MessageLexicalTerm("u:" + "a" * 24, 2),),
                )
                session.message_vectors.publish(
                    job_id=job.id, vector_space=space, vectors=(vector,), scope=scope
                )
                expected.append((job.id, vector))
                if dimensions != 8192:
                    # Only one active build may own this source. Retire each
                    # earlier synthetic build through its owner while retaining
                    # its exact vectors and descriptor for recovery.
                    session.relevance_projections.invalidate(
                        job_id=job.id,
                        authorization_digest=coordination.authorization_digest,
                        expected_lifecycle_state=coordination.lifecycle_state,
                        expected_acquisition_generation=coordination.acquisition_generation,
                        expected_checkpoint_revision=coordination.checkpoint.revision,
                        expected_target_revision=coordination.checkpoint.target_revision,
                        now=NOW,
                    )
        return tuple(expected)

    def test_exact_vectors_and_lexical_terms_survive_native_replacement(self):
        from branespace.data_layer.oracle.runtime.restoration import OracleManagedStorageRestoration

        history = self.enroll()
        provider = self.provider(history)
        expected = self._publish_vectors(provider)
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        restoration = OracleManagedStorageRestoration(
            self.operator, self.runtime, self.revision, expected_history=history
        )
        with restoration.capture(
            expected_history=history,
            departed=departed,
            native_tool_directory=None,
            archive_path=self.home / "backup",
        ) as backup:
            self.assertEqual(backup.tool_version, "branespace-oracle-datapump-v1")
            self.assertEqual(backup.object_roster, ())
        namespace.resume_after_drain()
        with provider.session() as session, session.transaction():
            # Synthetic loss in this disposable database challenges actual
            # replacement, not merely reading back the original native values.
            with session._connection.cursor() as cursor:
                cursor.execute("DELETE FROM relevance_message_vectors")
                cursor.execute("SELECT COUNT(*) FROM relevance_message_lexical_terms")
                self.assertEqual(cursor.fetchone()[0], 0)
            newer = session.events.append(
                event_type="test.vector.archive.newer", source="test", actor_id=None, payload={}
            )
        departed = namespace.drain()
        with restoration.capture(
            expected_history=history,
            departed=departed,
            native_tool_directory=None,
            archive_path=self.home / "safety",
            boundary=(
                backup.fingerprint.history.history_id,
                backup.fingerprint.event_id,
                backup.fingerprint.event_sequence,
            ),
        ) as current:
            retention = current.retention
        transition = replace(
            self.transition(history, departed),
            backup_event_id=backup.fingerprint.event_id,
            backup_event_sequence=backup.fingerprint.event_sequence,
            backup_digest=backup.archive_digest,
            fingerprint_digest=backup.fingerprint.digest,
            tail_digest=retention.tail_digest,
            review_digest=retention.review_digest,
            exclusions_digest=retention.exclusions_digest,
        )
        with restoration.restoration(expected_history=history, departed=departed) as lease:
            with lease.prepare_replacement(
                native_tool_directory=None,
                archive_path=self.home / "backup",
                archive_digest=backup.archive_digest,
                fingerprint=backup.fingerprint,
                tool_version=backup.tool_version,
            ) as prepared:
                self.assertEqual(prepared.replace(), backup.fingerprint)
            admission = lease.publish_history(transition, retention)
        restoration.verify_publication(admission, retention)
        stamp = restoration.finish_restoration(transition, admission)
        self.assertEqual(stamp.history_id, transition.history_id)
        with self.provider(admission).session() as session, session.read_snapshot():
            for job, vector in expected:
                self.assertEqual(session.message_vectors.read_page(job_id=job), (vector,))
            self.assertIsNone(session.events.get_event(newer.id))
        with self.assertRaises(CoreStorageUnavailable), provider.session():
            self.fail("Pre-restoration history reopened.")

    def test_vector_catalog_drift_is_rejected_before_replacement(self):
        from branespace.data_layer.oracle.database.catalog import identifier, require_catalog
        from branespace.data_layer.oracle.database.connection import open_connection

        with open_connection(self.operator) as connection, connection.cursor() as cursor:
            require_catalog(connection)
            cursor.execute("ALTER TABLE relevance_message_vectors ADD unadmitted VECTOR(3,FLOAT32)")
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
            cursor.execute("ALTER TABLE relevance_message_vectors ADD unadmitted VECTOR(3,FLOAT64)")
            with self.assertRaisesRegex(CoreStorageUnavailable, "vector representation"):
                read_catalog(connection)
