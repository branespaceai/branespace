"""Private deletion through real selected stores, lifecycle owners and object custody."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.core.context import BoundModelControllerSnapshot
from branespace.app.services.agents.runs.core.model_child import (
    append_model_intent_in_current_transaction,
    append_model_started_in_current_transaction,
    incomplete_attempt,
)
from branespace.app.services.agents.runs.managed.contracts import OriginEngineResult
from branespace.app.services.agents.runs.managed.turns import node_registry
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionBusy,
    AgentSessionNotFound,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ARCHIVE_COMMAND,
    AGENT_SESSION_DELETE_COMMAND,
    AGENT_SESSION_RESTORE_COMMAND,
)
from branespace.app.services.agents.sessions.lifecycle.private_deletions import (
    delete_owned_conversation_in_transaction,
    reconcile_owned_content_deletions_in_transaction,
    reconcile_service_content_deletions,
)
from branespace.app.services.agents.sessions.lifecycle.private_mutations import (
    mutate_owned_conversation_in_transaction,
)
from branespace.app.services.governance.identity.managed import registry_for_session
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.governance.managed_identity import ExternalIdentityKey
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.integration.agents.runs.lifecycle import test_managed_completion as completion
from tests.integration.agents.runs.lifecycle import test_managed_turn_admission as admission
from tests.integration.agents.runs.lifecycle.test_storage_phases import child_context, child_intent
from tests.integration.substrate.persistence.test_direct_turn_storage import DirectTurnContract


class PrivateDeletionContract:
    accept = completion.ManagedCompletionContract.accept
    known_result = completion.ManagedCompletionContract.known_result
    finish = completion.ManagedCompletionContract.finish
    finish_in = completion.ManagedCompletionContract.finish_in

    def setUp(self):
        admission.ManagedTurnAdmissionContract.setUp(self)
        self.owner = self.authority.principal_scope
        self.accepted = self.accept()
        self.turn = self.finish(self.accepted, self.known_result(self.accepted))
        self.objects = LocalObjectStore(root=self.home / "objects")
        with self.provider.session() as session, session.transaction() as scope:
            self.other = (
                registry_for_session(session)
                .provision(
                    ExternalIdentityKey(self.key.context_id, self.key.issuer, "bob"),
                    actor_id="local.node.operator",
                    scope=scope,
                )
                .principal_scope
            )
        self.archive()

    def archive(self, archived=True, key="archive"):
        with self.provider.session() as session, session.transaction() as scope:
            mutate_owned_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.owner,
                clock=lambda: admission.NOW,
                conversation_id=self.conversation,
                title=None,
                archived=archived,
                command_name=AGENT_SESSION_ARCHIVE_COMMAND
                if archived
                else AGENT_SESSION_RESTORE_COMMAND,
                event_type=AGENT_SESSION_ARCHIVED_EVENT_TYPE
                if archived
                else AGENT_SESSION_RESTORED_EVENT_TYPE,
                authority_scope="delete-proof",
                idempotency_key=key,
                actor_id=self.owner.principal_id,
                origin="managed.http",
            )

    def delete(self, owner=None, key="delete"):
        with self.provider.session() as session, session.transaction() as scope:
            return delete_owned_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.owner if owner is None else owner,
                clock=lambda: admission.NOW,
                conversation_id=self.conversation,
                authority_scope="delete-proof",
                idempotency_key=key,
                actor_id=self.owner.principal_id,
                origin="managed.http",
            )

    def cleanup(self, owner=None):
        with self.provider.session() as session, session.transaction() as scope:
            return reconcile_owned_content_deletions_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.owner if owner is None else owner,
                conversation_id=self.conversation,
                objects=self.objects,
            )

    def execute(self, sql, values=()):
        if hasattr(self.provider, "destination"):
            sql = sql.replace("?", "%s")
        with self.provider.session() as session, session.transaction():
            session._connection.execute(sql, values)

    def test_delete_removes_private_graph_retains_independent_run_and_exact_receipt(self):
        result = self.delete()
        self.assertFalse(result.duplicate)
        self.assertTrue(result.content_cleanup_pending)
        with self.provider.session() as session, session.transaction() as scope:
            self.assertIsNone(session.branes.get_brane(self.conversation))
            self.assertIsNone(session.branes.get_brane(self.turn.turn_id))
            self.assertIsNone(session.branes.get_brane(self.turn.submitted_message_id))
            self.assertIsNone(session.branes.get_brane(self.turn.output_message_id))
            self.assertIsNotNone(session.runtime.get_job(self.accepted.lifecycle.job_id))
            self.assertEqual(
                session.enrolled_nodes.get_attempt(
                    self.accepted.retained_authority_id, scope=scope
                ).custody_state,
                "settled",
            )
            self.assertIsNotNone(session.deletions.get_owned(self.conversation, self.owner))
        self.assertTrue(self.delete().duplicate)
        with self.assertRaises(AgentSessionNotFound):
            self.delete(key="different-command")
        self.assertEqual(self.cleanup(), 0)
        self.assertFalse(self.delete().content_cleanup_pending)
        for identity in (self.turn.submitted_content_object_id, self.turn.output_content_object_id):
            self.assertFalse(self.objects.exists(ObjectId(identity)))

    def test_other_principal_denied_before_receipts_and_object_paths(self):
        with self.provider.session() as session:
            receipt_type = type(session.idempotency)
        for deleted in (False, True):
            if deleted:
                self.delete()
            with (
                patch.object(
                    receipt_type, "reserve", side_effect=AssertionError("private receipt")
                ),
                self.assertRaises(AgentSessionNotFound),
            ):
                self.delete(owner=self.other)
            with (
                patch.object(self.objects, "delete", side_effect=AssertionError("private object")),
                self.assertRaises(AgentSessionNotFound),
            ):
                self.cleanup(owner=self.other)

    def test_cleanup_preserves_content_referenced_by_independent_resource_graph(self):
        with self.provider.session() as session, session.transaction() as scope:
            body = MessageContentReader(
                session.structured_content, self.turn.submitted_message_id
            ).get(ObjectId(self.turn.submitted_content_object_id))
            session.structured_content.publish(
                brane_id=self.other.private_space_id,
                schema_id="core.message.content.v1",
                content=body,
                scope=scope,
            )
            BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            ).create_relation_in_current_transaction(
                scope=scope,
                relation_type="test.independent.content",
                actor_id="local.node.operator",
                participants=(
                    RelationParticipant(
                        "owner", RelationTargetType.BRANE, self.other.private_space_id, 1
                    ),
                    RelationParticipant(
                        "content",
                        RelationTargetType.OBJECT,
                        self.turn.submitted_content_object_id,
                        2,
                    ),
                ),
            )
        self.delete()
        self.assertEqual(self.cleanup(), 0)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                MessageContentReader(session.structured_content, self.other.private_space_id).get(
                    ObjectId(self.turn.submitted_content_object_id)
                ),
                body,
            )
        self.assertFalse(self.objects.exists(ObjectId(self.turn.submitted_content_object_id)))
        self.assertFalse(self.objects.exists(ObjectId(self.turn.output_content_object_id)))

    def test_cleanup_interruption_is_durable_and_duplicate_resumes(self):
        self.delete()
        with patch.object(self.objects, "delete", side_effect=OSError("synthetic busy")):
            self.assertEqual(self.cleanup(), 2)
        self.assertTrue(self.delete().content_cleanup_pending)
        self.assertEqual(self.cleanup(), 0)
        self.assertEqual(self.cleanup(), 0)

    def test_receipt_failure_rolls_back_graph_event_queue_and_tombstone(self):
        with self.provider.session() as session:
            receipt_type = type(session.idempotency)
        with (
            patch.object(receipt_type, "complete", side_effect=AgentSessionUnavailable),
            self.assertRaises(AgentSessionUnavailable),
        ):
            self.delete()
        with self.provider.session() as session, session.read_snapshot():
            self.assertIsNone(session.deletions.get_owned(self.conversation, self.owner))
            self.assertIsNotNone(
                session.conversations.get_private_session(self.conversation, self.owner)
            )
        self.assertFalse(self.delete().duplicate)

    def test_lost_commit_acknowledgement_never_reclassifies_delete(self):
        provider = self.provider

        class LostAcknowledgement:
            @contextmanager
            def session(self, **kwargs):
                with provider.session(**kwargs) as session:
                    yield session
                raise TransactionCommitOutcomeUnknownError("synthetic acknowledgement loss")

        self.provider = LostAcknowledgement()
        with self.assertRaises(TransactionCommitOutcomeUnknownError):
            self.delete()
        self.provider = provider
        self.assertTrue(self.delete().duplicate)

    def test_tombstone_owner_swap_cannot_authorize_receipt_or_cleanup(self):
        self.delete()
        self.execute(
            "UPDATE private_conversation_deletions SET principal_id = ?, private_space_id = ?",
            (self.other.principal_id, self.other.private_space_id),
        )
        with self.assertRaises(ResourceAuthorityError):
            self.delete(owner=self.other)
        with (
            patch.object(self.objects, "delete", side_effect=AssertionError("forged custody")),
            self.assertRaises(ResourceAuthorityError),
        ):
            self.cleanup(owner=self.other)

    def test_false_receipt_and_forged_cleanup_candidate_fail_closed(self):
        self.delete()
        self.execute(
            "UPDATE command_idempotency SET invocation_id = ? WHERE command_name = ?",
            (str(uuid4()), AGENT_SESSION_DELETE_COMMAND),
        )
        with self.assertRaises(AgentSessionUnavailable):
            self.delete()
        foreign = self.objects.put(b"Synthetic unrelated private bytes").object_id
        with self.provider.session() as session, session.transaction():
            # A future canonical-shaped fact does not retroactively enlarge the
            # object set authorized by the already committed deletion.
            session.events.append(
                event_type="kernel.conversation_inputs.updated",
                source="kernel.conversation_inputs",
                actor_id=self.owner.principal_id,
                payload=dict(
                    session_id=self.conversation,
                    input_id=str(uuid4()),
                    command_object_id=foreign.value,
                ),
            )
        self.execute(
            "INSERT INTO conversation_agent_session_content_deletions "
            "(session_id,content_object_id,deletion_event_id,created_at) "
            "SELECT conversation_id,?,deletion_event_id,'2026-10-05T12:00:00.000Z' FROM private_conversation_deletions",
            (foreign.value,),
        )
        self.assertEqual(self.cleanup(), 1)
        self.assertTrue(self.objects.exists(foreign))

    def test_missing_turn_projection_cannot_disguise_live_canonical_history(self):
        self.execute("DELETE FROM conversation_agent_turns WHERE turn_id = ?", (self.turn.turn_id,))
        with self.assertRaises(AgentSessionBusy):
            self.delete()

    seed_intake = DirectTurnContract.seed_intake

    def insert(self, session, table, record):
        marker = "%s" if hasattr(self.provider, "destination") else "?"
        session._connection.execute(
            f"INSERT INTO {table} ({', '.join(record)}) VALUES ({', '.join(marker for _ in record)})",
            tuple(record.values()),
        )

    def test_active_or_missing_routing_projection_cannot_hide_work(self):
        with self.provider.session() as session, session.transaction() as scope:
            self.seed_intake(session, scope, self.conversation, "routing", projection=False)
        with self.assertRaises(AgentSessionBusy):
            self.delete()

    def test_pending_input_owner_projection_substitution_cannot_remove_foreign_graph(self):
        with self.provider.session() as session, session.transaction() as scope:
            self.seed_intake(session, scope, self.conversation, "pending")
        self.execute(
            "UPDATE conversation_pending_inputs SET session_id = ?", (self.other.private_space_id,)
        )
        with self.assertRaises(AgentSessionBusy):
            self.delete()

    def test_service_restart_cleanup_has_budget_and_survives_membership_revocation(self):
        self.delete()
        with self.provider.session() as session, session.transaction() as scope:
            registry_for_session(session).set_state(
                self.key,
                state="revoked",
                expected_revision=1,
                actor_id="local.node.operator",
                scope=scope,
            )
        result = reconcile_service_content_deletions(
            provider=self.provider, namespace=self.handle, objects=self.objects, limit=1
        )
        self.assertEqual((result.completed, result.pending), (1, 1))
        result = reconcile_service_content_deletions(
            provider=self.provider, namespace=self.handle, objects=self.objects, limit=1
        )
        self.assertEqual((result.completed, result.pending), (1, 0))

    def test_service_cleanup_draining_namespace_never_accesses_objects(self):
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        self.delete()
        self.namespace.drain()
        with (
            patch.object(self.objects, "delete", side_effect=AssertionError("drained deletion")),
            self.assertRaises(NamespaceAdmissionError),
        ):
            reconcile_service_content_deletions(
                provider=self.provider, namespace=self.handle, objects=self.objects
            )

    def test_service_cleanup_rechecks_namespace_after_acquiring_writer(self):
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        self.delete()

        @contextmanager
        def stale_admission(session):
            with self.handle.admission(session):
                self.namespace.drain()
                yield

        stale = SimpleNamespace(
            admission=stale_admission, validate_transaction=self.handle.validate_transaction
        )
        with (
            patch.object(self.objects, "delete", side_effect=AssertionError("stale permit")),
            self.assertRaises(NamespaceAdmissionError),
        ):
            reconcile_service_content_deletions(
                provider=self.provider, namespace=stale, objects=self.objects
            )

    def test_deleted_record_wrong_scope_and_foreign_participant_are_rejected(self):
        with (
            self.provider.session() as first,
            first.transaction() as scope,
            self.provider.session(readonly=True) as second,
        ):
            with self.assertRaises(TransactionScopeError):
                second.deletions.terminal_turn_facts(self.conversation, scope=scope)
            with (
                patch.object(first, "deletions", second.deletions),
                self.assertRaises(TransactionScopeError),
            ):
                first.require_participants(scope)
            first.require_participants(scope)

    def test_terminal_unknown_and_revoked_intake_still_block_unresolved_custody(self):
        # A second real turn reaches an uncertain external outcome and terminal
        # conversation state while its prior-attempt custody must remain durable.
        self.archive(False, key="restore")
        self.arguments.update(
            operation_id=str(uuid4()), attempt_id=str(uuid4()), idempotency_key=str(uuid4())
        )
        binding = replace(
            self.registration.target.attempt,
            operation_id=self.arguments["operation_id"],
            attempt_id=self.arguments["attempt_id"],
        )
        self.registration = replace(
            self.registration,
            credential_id=str(uuid4()),
            verifier_digest="b" * 64,
            target=replace(self.registration.target, attempt=binding),
        )
        self.arguments["evidence_registration"] = self.registration
        accepted = self.accept()
        context = child_context(accepted.facts)
        with self.provider.session() as session, session.transaction() as scope:
            intent = append_model_intent_in_current_transaction(
                session=session,
                scope=scope,
                context=context,
                intent_payload=child_intent(
                    accepted.facts, accepted.lifecycle, self.arguments["operation_id"], context
                ),
            )
            started = append_model_started_in_current_transaction(
                session=session, scope=scope, context=context
            )
        attempt = incomplete_attempt(
            "outcome_unknown",
            child_model_invocation_id=context.invocation_id,
            intent_event=intent,
            started_event=started,
        )
        unknown = OriginEngineResult(None, True, BoundModelControllerSnapshot(1, False, attempt))
        turn = self.finish(accepted, unknown)
        self.assertEqual(turn.state, "outcome_unknown")
        with self.provider.session() as session, session.transaction() as scope:
            node_registry(session).revoke_evidence(
                accepted.retained_authority_id,
                expected_revision=accepted.retained_authority_revision,
                actor_id="local.node.operator",
                scope=scope,
            )
        self.archive(key="archive-after-unknown")
        with self.assertRaises(AgentSessionBusy):
            self.delete()


class SQLitePrivateDeletionTests(PrivateDeletionContract, unittest.TestCase):
    prepare_storage = admission.SQLiteManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLPrivateDeletionTests(PrivateDeletionContract, unittest.TestCase):
    prepare_storage = admission.PostgreSQLManagedTurnAdmissionTests.prepare_storage


class LocalDeletionOutcomeTests(unittest.TestCase):
    def test_confirmed_deletion_survives_unknown_cleanup_acknowledgement(self):
        import tempfile
        from pathlib import Path

        from branespace.app.services.agents.sessions.contracts.errors import (
            AgentSessionOutcomeUnknown,
        )
        from tests.support.agents.runs.session_service import configured_service

        with tempfile.TemporaryDirectory() as directory:
            service, _, _ = configured_service(Path(directory))
            arguments = dict(command_origin="local.http", authority_scope="local-delete")
            conversation = service.create_session(
                **arguments, idempotency_key="create"
            ).session.session_id
            service.archive_session(session_id=conversation, **arguments, idempotency_key="archive")
            with patch(
                "branespace.app.services.agents.sessions.lifecycle.session_mutations.reconcile_pending_content_deletions",
                side_effect=AgentSessionOutcomeUnknown,
            ):
                result = service.delete_archived_session(
                    session_id=conversation, **arguments, idempotency_key="delete"
                )
            self.assertFalse(result.duplicate)
            self.assertTrue(result.content_cleanup_pending)
            self.assertTrue(
                service.delete_archived_session(
                    session_id=conversation, **arguments, idempotency_key="delete"
                ).duplicate
            )
