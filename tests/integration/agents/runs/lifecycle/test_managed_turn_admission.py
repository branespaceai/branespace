"""Actual selected-store turn admission; provider execution is a separate proof."""

import os
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.managed.operation import (
    MANAGED_MODEL_EVIDENCE_CONTRACT,
    read_managed_operation,
)
from branespace.app.services.agents.runs.managed.turns import (
    ManagedTurnUnavailable,
    accept_managed_turn_in_transaction,
    node_registry,
)
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
)
from branespace.app.services.governance.identity.managed import registry_for_session
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialRegistration,
    NodeCredentialTarget,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDocument,
)
from branespace.kernel.domain.governance.managed_identity import (
    EnrolledNodeDenied,
    ExternalIdentityKey,
    NodeAuthorityScope,
    PriorAttemptBinding,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetService,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.agents.runs.bindings import prepared_binding


def identity():
    return str(uuid4())


NOW = datetime(2026, 10, 5, 12, tzinfo=UTC)
STAMP = "2026-10-05T12:00:00.000Z"


@contextmanager
def admitted_transaction(case):
    with (
        case.provider.session() as session,
        case.handle.admission(session),
        session.transactions.transaction() as scope,
    ):
        yield session, scope


class ManagedTurnAdmissionContract:
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = ensure_home(Path(temporary.name) / "home")
        self.prepare_storage()
        self.handle = self.namespace.start_service()
        self.addCleanup(self.handle.close)
        self.key = ExternalIdentityKey("work", "https://id.example.test", "alice")
        self.registered = prepared_binding().facts
        self.credential = identity()
        self.digest = "8" * 64
        with self.provider.session() as session, session.transactions.transaction() as scope:
            membership = registry_for_session(session).provision(
                self.key, actor_id="local.node.operator", scope=scope
            )
            stamp = self.handle.stamp
            self.authority = NodeAuthorityScope(
                stamp.store_id, stamp.history_id, "work", membership.principal_scope
            )
            self.node = node_registry(session).enroll(
                self.authority,
                credential_id=self.credential,
                verifier_digest=self.digest,
                actor_id="local.node.operator",
                scope=scope,
            )
            conversation, _ = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=membership.principal_scope,
                clock=lambda: NOW,
                authority_scope="proof",
                idempotency_key=identity(),
            )
            self.conversation = conversation.conversation_id
        with self.provider.session() as session:
            self.preset = (
                AgentRunCompositionPresetService(
                    presets=session.presets,
                    events=session.events,
                    transactions=session.transactions,
                )
                .create(
                    preset_id="preset_" + uuid4().hex,
                    document=AgentRunCompositionPresetDocument(
                        "Bound model-only",
                        self.registered.agent_provider_id,
                        self.registered.agent_provider_plugin_id,
                        self.registered.model_provider_id,
                        self.registered.model_provider_plugin_id,
                        self.registered.selected_model_id,
                    ),
                    timestamp=STAMP,
                    command_origin="local.cli",
                    actor_id="local.node.operator",
                )
                .record
            )
            model = self.registered.model_authority_scope
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant(
                caller_plugin_id=self.registered.agent_provider_plugin_id,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=model.schema_id,
                authority_scope=model.payload,
                authority_scope_digest=model.digest,
                actor_id="local.node.operator",
            )
        self.arguments = dict(
            runtime=self.handle,
            app_home=self.home,
            registered=self.registered,
            authority=self.authority,
            node_id=self.node.node_id,
            node_revision=self.node.revision,
            credential_id=self.credential,
            credential_digest=self.digest,
            origin_generation_id=identity(),
            operation_id=identity(),
            attempt_id=identity(),
            conversation_id=self.conversation,
            preset_id=self.preset.preset_id,
            preset_revision=self.preset.revision,
            text_blocks=("Synthetic private text",),
            idempotency_key=identity(),
            now=NOW,
        )

        binding = PriorAttemptBinding(
            self.authority,
            self.node.node_id,
            self.arguments["operation_id"],
            self.arguments["attempt_id"],
            self.arguments["origin_generation_id"],
            MANAGED_MODEL_EVIDENCE_CONTRACT,
        )
        self.registration = NodeCredentialRegistration(
            identity(),
            "a" * 64,
            NodeCredentialTarget(
                "https://service.example.test",
                self.authority,
                "prior_attempt_evidence",
                binding,
            ),
        )
        self.arguments.update(
            evidence_registration=self.registration, service_origin="https://service.example.test"
        )

    def accept(self, **changes):
        with admitted_transaction(self) as (session, scope):
            return accept_managed_turn_in_transaction(
                session=session, scope=scope, **{**self.arguments, **changes}
            )

    def test_atomic_claim_has_canonical_managed_parent_and_duplicate_never_reexecutes(self):
        accepted = self.accept()
        self.assertFalse(accepted.duplicate)
        self.assertEqual(accepted.turn.state, "running")
        self.assertEqual(accepted.turn.command_origin, "managed.http")
        self.assertEqual(
            accepted.turn.claimed_generation_id, self.arguments["origin_generation_id"]
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            event = session.events.get_event(accepted.turn.accepted_event_id)
            self.assertNotIn("attachments", event.payload)
            saved = session.turns.get(accepted.turn.turn_id)
            self.assertEqual(saved.attachments, ())
            self.assertFalse(saved.attachment_egress_confirmed)
            job = session.runtime.get_job(accepted.lifecycle.job_id)
            self.assertEqual(job.payload["initiator"]["managed"]["node_id"], self.node.node_id)
            self.assertEqual(job.payload["initiator"]["managed"]["turn_id"], accepted.turn.turn_id)
            self.assertEqual(
                job.payload["initiator"]["actor_id"], self.authority.principal_scope.principal_id
            )
            before = len(session.events.list_events())
        duplicate = self.accept()
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn, accepted.turn)
        self.assertIsNone(duplicate.lifecycle)
        self.assertIsNone(duplicate.facts)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.events.list_events()), before)

    def test_restart_reconstructs_binding_from_canonical_admission(self):
        accepted = self.accept()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            operation = read_managed_operation(session, scope, job_id=accepted.lifecycle.job_id)
            self.assertEqual(operation.facts, accepted.facts)
            self.assertEqual(operation.lifecycle, accepted.lifecycle)
            self.assertEqual(operation.authority, self.authority)
            self.assertEqual(operation.turn, accepted.turn)

    def test_duplicate_rejects_mutated_content_and_state_projection(self):
        accepted = self.accept()
        for assignment, restore in (
            (
                "submitted_content_object_id='" + "a" * 64 + "'",
                "submitted_content_object_id='" + accepted.turn.submitted_content_object_id + "'",
            ),
            ("state='cancellation_requested'", "state='running'"),
        ):
            with self.provider.session() as session, session.transactions.transaction():
                session._connection.execute("UPDATE conversation_agent_turns SET " + assignment)
            with self.assertRaises(ManagedTurnUnavailable):
                self.accept()
            with self.provider.session() as session, session.transactions.transaction():
                session._connection.execute("UPDATE conversation_agent_turns SET " + restore)

    def revoke_membership(self):
        with self.provider.session() as session, session.transactions.transaction() as scope:
            registry_for_session(session).set_state(
                self.key,
                state="revoked",
                expected_revision=1,
                actor_id="local.node.operator",
                scope=scope,
            )

    def test_revoke_after_request_preparation_denies_admission(self):
        self.revoke_membership()
        with self.assertRaises(EnrolledNodeDenied):
            self.accept()
        self.assert_no_turn()

    def test_wrong_node_credential_target_preset_or_scope_cannot_write(self):
        for changes in (
            {"credential_digest": "9" * 64},
            {"authority": replace(self.authority, history_id=identity())},
            {"preset_revision": "rev_" + uuid4().hex},
            {"conversation_id": identity()},
        ):
            with self.subTest(fields=tuple(changes)), self.assertRaises((RuntimeError, ValueError)):
                self.accept(**changes)
        self.assert_no_turn()

    def test_current_model_grant_revocation_denies(self):
        model = self.registered.model_authority_scope
        with self.provider.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke(
                caller_plugin_id=self.registered.agent_provider_plugin_id,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=model.schema_id,
                authority_scope_digest=model.digest,
                actor_id="local.node.operator",
            )
        with self.assertRaises(ManagedTurnUnavailable):
            self.accept()
        self.assert_no_turn()

    def test_rollback_removes_graph_lifecycle_and_receipt_together(self):
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            admitted_transaction(self) as (session, scope),
        ):
            accepted = accept_managed_turn_in_transaction(
                session=session, scope=scope, **self.arguments
            )
            raise RuntimeError("rollback")
        self.assert_no_turn()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.runtime.get_job(accepted.lifecycle.job_id))
            self.assertIsNone(session.branes.get_brane(accepted.turn.turn_id))
        self.assertFalse(self.accept().duplicate)

    def test_namespace_drain_denies_prepared_request(self):
        self.namespace.drain()
        with self.assertRaises(NamespaceAdmissionError):
            self.accept()
        self.assert_no_turn()

    def test_preset_projection_without_matching_canonical_event_denies_before_admission(self):
        with self.provider.session() as session, session.transactions.transaction():
            session.presets.replace(
                preset_id=self.preset.preset_id,
                document=replace(self.preset.document, display_name="Unproven projection"),
                revision=self.preset.revision,
                timestamp=STAMP,
            )
        with self.assertRaises(ManagedTurnUnavailable):
            self.accept()
        self.assert_no_turn()

    def assert_no_turn(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.turns.list_for_conversation(
                    conversation_id=self.conversation,
                    limit=10,
                ),
                (),
            )


class SQLiteManagedTurnAdmissionTests(ManagedTurnAdmissionContract, unittest.TestCase):
    def prepare_storage(self):
        from branespace.data_layer.sqlite.runtime.namespace import SQLiteManagedNamespace

        initialize_selected_core(self.home)
        selected = self.enterContext(select_core_storage(self.home))
        self.provider = selected.conversation_storage()
        self.namespace = SQLiteManagedNamespace(
            self.provider.path, expected_store_id=selected.binding.identity.store_id
        )
        self.namespace.provision()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLManagedTurnAdmissionTests(ManagedTurnAdmissionContract, unittest.TestCase):
    def prepare_storage(self):
        from tests.integration.governance.managed_access.test_managed_http import (
            ManagedPostgreSQLHttpTests,
        )

        ManagedPostgreSQLHttpTests.prepare_storage(self)
