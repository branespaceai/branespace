"""Selected native origin custody; synthetic receipts do not qualify transport."""

import hashlib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.kernel.domain.agents.runs.managed_execution import (
    ORIGIN_CUSTODY_CHANGED,
    ORIGIN_CUSTODY_PREPARED,
    ORIGIN_CUSTODY_SOURCE,
    ManagedAgentRunOrigin,
    OriginAttemptAssignment,
    OriginAttemptPreparation,
    OriginCredentialReference,
    OriginCustodyError,
    OriginModelDispatchObservation,
)
from branespace.kernel.domain.governance.identity import LOCAL_OPERATOR_BINDING
from branespace.kernel.domain.governance.managed_identity import (
    NodeAuthorityScope,
    PriorAttemptBinding,
)
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.agent_runs.origin_custody import OriginAttemptCustodyRegistry
from tests.integration.agents.runs.lifecycle import test_origin_custody as custody_fixture
from tests.integration.substrate.branes import test_selected_origin_stores as origin_fixture
from tests.integration.substrate.restore.native import fixture

identifier = origin_fixture.identifier


def digest():
    return hashlib.sha256(uuid4().bytes).hexdigest()


def service(session):
    return OriginAttemptCustodyRegistry(
        attempts=session.origin_attempts,
        registry=origin_fixture.registry(session),
        events=session.events,
        transactions=session.transactions,
    )


def fault_session(connection, *, postgresql):
    session = origin_fixture.fault_participants(connection, postgresql=postgresql)
    if postgresql:
        from branespace.data_layer.postgresql.agents.inputs.origin import (
            PostgreSQLOriginAttemptStore,
        )

        adapter = PostgreSQLOriginAttemptStore
    else:
        from branespace.data_layer.sqlite.agents.origin_custody.store import (
            SQLiteOriginAttemptStore,
        )

        adapter = SQLiteOriginAttemptStore
    session.origin_attempts = adapter(connection, transactions=session.transactions)
    return session


class OriginAttemptContract:
    initialize_origin = origin_fixture.OriginStoreContract.initialize_origin
    join = origin_fixture.OriginStoreContract.join

    def initialize_attempt(self):
        self.initialize_origin()
        self.context = self.join()
        self.owner = self.local.principal_id
        config = self.context.configuration
        binding = PriorAttemptBinding(
            NodeAuthorityScope(config.store_id, config.history_id, config.context_id, self.remote),
            identifier(),
            identifier(),
            identifier(),
            identifier(),
            "managed.agent.execution.evidence.v1",
        )
        self.preparation = OriginAttemptPreparation(
            self.context.context_id,
            self.context.revision,
            config.service_origin,
            binding,
            OriginCredentialReference(
                identifier(), digest(), SecretRef("os", "synthetic-new-work")
            ),
            OriginCredentialReference(
                identifier(), digest(), SecretRef("os", "synthetic-evidence")
            ),
            "sha256:" + digest(),
        )
        origin = ManagedAgentRunOrigin(
            config.store_id,
            config.history_id,
            1,
            config.context_id,
            self.remote.principal_id,
            self.remote.private_space_id,
            binding.node_id,
            binding.origin_generation,
            binding.operation_id,
            binding.attempt_id,
            identifier(),
        )
        self.assignment = OriginAttemptAssignment(
            origin,
            identifier(),
            identifier(),
            identifier(),
            "sha256:" + digest(),
            "sha256:" + digest(),
            "sha256:" + digest(),
            identifier(),
            100,
            identifier(),
            1,
        )
        self.custody = self.prepare()

    def prepare(self, preparation=None, *, vault_confirmed=True):
        with self.storage.session() as session, session.transaction() as scope:
            return service(session).record_prepared(
                self.preparation if preparation is None else preparation,
                local_principal_id=self.owner,
                vault_confirmed=vault_confirmed,
                actor_id=LOCAL_OPERATOR_BINDING,
                scope=scope,
            )

    def call(self, method, *args, **kwargs):
        with self.storage.session() as session, session.transaction() as scope:
            current = getattr(service(session), method)(
                self.custody.custody_id,
                *args,
                local_principal_id=self.owner,
                expected_revision=self.custody.revision,
                actor_id=LOCAL_OPERATOR_BINDING,
                scope=scope,
                **kwargs,
            )
        self.custody = current
        return current

    def read(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.origin_attempts.get(
                self.custody.custody_id, local_principal_id=self.owner
            )

    def enter_engine(self):
        self.call("assign", self.assignment)
        self.call("mark_engine_entered")

    def observe_dispatch(self):
        self.enter_engine()
        child = identifier()
        self.call("mark_model_start_requested", child)
        dispatch = OriginModelDispatchObservation(
            child,
            identifier(),
            101,
            identifier(),
            102,
            self.assignment.retained_authority_id,
            self.assignment.retained_authority_revision,
        )
        self.call("record_model_dispatch", dispatch)

    def leave(self):
        with self.storage.session() as session, session.transaction() as scope:
            return origin_fixture.contexts(session).leave(
                self.context.context_id,
                local_principal_id=self.owner,
                expected_revision=self.context.revision,
                actor_id=LOCAL_OPERATOR_BINDING,
                scope=scope,
            )

    def test_reopen_exact_lookup_and_closed_settlement_keep_only_origin_metadata(self):
        self.assertEqual(self.prepare(), self.custody)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            attempts = session.origin_attempts
            self.assertEqual(
                attempts.find_attempt(self.preparation, local_principal_id=self.owner), self.custody
            )
            self.assertEqual(
                attempts.find_operation(
                    self.preparation.binding.operation_id, local_principal_id=self.owner
                ),
                self.custody,
            )
            self.assertEqual(
                attempts.list_unresolved(local_principal_id=self.owner), (self.custody,)
            )
            self.assertIsNone(attempts.get(identifier(), local_principal_id=self.owner))
            self.assertIsNone(attempts.find_operation(identifier(), local_principal_id=self.owner))
            row = session._connection.execute("SELECT COUNT(*) AS total FROM jobs").fetchone()
            self.assertEqual(row["total"], 0)
        self.observe_dispatch()
        self.call("mark_model_effect_entered")
        self.call(
            "settle",
            owner=custody_fixture.SyntheticReceiptOwner(self.assignment, disposition="settled"),
        )
        self.assertEqual(self.read(), self.custody)
        self.assertTrue(self.custody.engine_entered and self.custody.model_effect_entered)
        self.assertEqual(self.custody.preparation, self.preparation)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.origin_attempts.list_unresolved(local_principal_id=self.owner), ()
            )
            payload = session.events.get_event(self.custody.prepared_event_id).payload
            self.assertEqual(
                payload["preparation"]["evidence"]["vault"]["secret_ref"], "os:synthetic-evidence"
            )
        with self.assertRaises(OriginCustodyError):
            self.call("mark_engine_entered")

    def test_uncertain_submission_is_retained_after_leave_and_cannot_execute(self):
        self.call("observe_unknown", "submission")
        self.leave()
        self.assertEqual(self.read(), self.custody)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.origin_attempts.list_unresolved(local_principal_id=self.owner),
                (self.custody,),
            )
        for method, args in (("assign", (self.assignment,)), ("mark_engine_entered", ())):
            with self.subTest(method=method), self.assertRaises(OriginCustodyError):
                self.call(method, *args)

    def test_leave_and_rejoin_do_not_refresh_captured_new_effect_authority(self):
        self.call("assign", self.assignment)
        left = self.leave()
        with self.assertRaises(OriginCustodyError):
            self.call("mark_engine_entered")
        with self.storage.session() as session, session.transaction() as scope:
            origin_fixture.contexts(session).rejoin(
                self.context.context_id,
                local_principal_id=self.owner,
                configuration=self.context.configuration,
                remote_scope=self.remote,
                expected_revision=left.revision,
                actor_id=LOCAL_OPERATOR_BINDING,
                scope=scope,
            )
        with self.assertRaises(OriginCustodyError):
            self.call("mark_engine_entered")
        self.assertEqual(self.read(), self.custody)

    def test_effect_evidence_after_leave_retains_unknown_and_never_replays(self):
        self.observe_dispatch()
        self.call("mark_model_effect_entered")
        self.leave()
        self.call("observe_unknown", "evidence")
        self.assertEqual(self.read().unknown_phases, ("evidence",))
        self.assertTrue(self.read().model_effect_entered)
        with self.assertRaises(OriginCustodyError):
            self.call("mark_model_effect_entered")

    def test_vault_readback_required_before_assignment(self):
        preparation = replace(
            self.preparation,
            binding=replace(
                self.preparation.binding, operation_id=identifier(), attempt_id=identifier()
            ),
        )
        self.custody = self.prepare(preparation, vault_confirmed=False)
        assignment = replace(
            self.assignment,
            origin=replace(
                self.assignment.origin,
                operation_id=preparation.binding.operation_id,
                attempt_id=preparation.binding.attempt_id,
            ),
        )
        with self.assertRaises(OriginCustodyError):
            self.call("assign", assignment)
        self.call("confirm_vault")
        self.call("assign", assignment)
        self.assertTrue(self.read().vault_confirmed)

    def test_foreign_owner_target_history_and_unsnapshotted_reads_refuse(self):
        with (
            self.storage.session() as session,
            self.assertRaises((OriginCustodyError, ConversationStorageError)),
        ):
            session.origin_attempts.list_unresolved(local_principal_id=self.owner)
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(OriginCustodyError),
        ):
            session.origin_attempts.get(self.custody.custody_id, local_principal_id=identifier())
        changed = replace(
            self.preparation,
            binding=replace(
                self.preparation.binding,
                authority_scope=replace(
                    self.preparation.binding.authority_scope, history_id=identifier()
                ),
            ),
        )
        with self.assertRaises(OriginCustodyError):
            self.prepare(changed)

    def test_stale_cas_and_scope_cannot_append_transition(self):
        stale = self.custody
        self.call("assign", self.assignment)
        with self.storage.session() as session, session.transaction() as scope:
            before = session.events.list_events()
            with self.assertRaises(OriginCustodyError):
                service(session).mark_engine_entered(
                    stale.custody_id,
                    local_principal_id=self.owner,
                    expected_revision=stale.revision,
                    actor_id=LOCAL_OPERATOR_BINDING,
                    scope=scope,
                )
            self.assertEqual(session.events.list_events(), before)
        with (
            self.storage.session() as session,
            session.transaction(),
            self.assertRaises(TransactionScopeError),
        ):
            session.origin_attempts.update(
                self.custody, expected_revision=self.custody.revision, scope=scope
            )

    def test_missing_projection_is_not_absence_in_any_lookup(self):
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                f"DELETE FROM origin_attempt_custody WHERE custody_id = {self.placeholder}",
                (self.custody.custody_id,),
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            for method, args in (
                ("get", (self.custody.custody_id,)),
                ("find_attempt", (self.preparation,)),
                ("find_operation", (self.preparation.binding.operation_id,)),
                ("list_unresolved", ()),
            ):
                with self.subTest(method=method), self.assertRaises(OriginCustodyError):
                    getattr(session.origin_attempts, method)(*args, local_principal_id=self.owner)

    def test_malformed_disposal_cannot_hide_missing_or_forged_projection(self):
        for remove in (False, True):
            with self.subTest(remove=remove):
                with self.storage.session() as session, session.transaction():
                    session.events.append(
                        event_type=ORIGIN_CUSTODY_CHANGED,
                        source="invalid.fixture.source",
                        actor_id=self.owner,
                        payload={
                            "custody_id": self.custody.custody_id,
                            "custody_state": "disposed",
                        },
                    )
                    if remove:
                        session._connection.execute(
                            f"DELETE FROM origin_attempt_custody WHERE custody_id = {self.placeholder}",
                            (self.custody.custody_id,),
                        )
                    else:
                        session._connection.execute(
                            "UPDATE origin_attempt_custody SET custody_state = 'disposed' "
                            f"WHERE custody_id = {self.placeholder}",
                            (self.custody.custody_id,),
                        )
                with (
                    self.storage.session(readonly=True) as session,
                    session.read_snapshot(),
                    self.assertRaises(OriginCustodyError),
                ):
                    session.origin_attempts.list_unresolved(local_principal_id=self.owner)

    def test_latest_wrong_source_is_not_authority_even_with_matching_projection(self):
        with self.storage.session() as session, session.transaction() as scope:
            changed = replace(self.custody, revision=2, unknown_phases=("submission",))
            fact = session.events.append(
                event_type=ORIGIN_CUSTODY_CHANGED,
                source="invalid.fixture.source",
                actor_id=self.owner,
                payload=changed.payload(),
            )
            with self.assertRaises(OriginCustodyError):
                session.origin_attempts.update(
                    replace(changed, source_event_id=fact.id), expected_revision=1, scope=scope
                )
            # Deliberately retain this corrupt fixture to challenge subsequent reads.
            # A real owner propagates the exception and rolls back its transaction.
        with self.assertRaises(OriginCustodyError):
            self.read()

    def test_committed_engine_entry_with_lost_ack_is_retained_and_not_repeated(self):
        self.call("assign", self.assignment)
        with self.storage.session() as session:
            connection = origin_fixture.LostAcknowledgementConnection(session._connection, "COMMIT")
            native = fault_session(connection, postgresql=self.placeholder == "%s")
            with (
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                native.transactions.transaction() as scope,
            ):
                entered = service(native).mark_engine_entered(
                    self.custody.custody_id,
                    local_principal_id=self.owner,
                    expected_revision=self.custody.revision,
                    actor_id=LOCAL_OPERATOR_BINDING,
                    scope=scope,
                )
            self.assertEqual(connection.dispatches, 1)
        self.custody = self.read()
        self.assertEqual(self.custody, entered)
        with self.assertRaises(OriginCustodyError):
            self.call("mark_engine_entered")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                sum(e.event_type == ORIGIN_CUSTODY_CHANGED for e in session.events.list_events()), 2
            )

    def test_rollback_ack_loss_keeps_uncertainty_and_does_not_repeat_mutation(self):
        with self.storage.session() as session:
            connection = origin_fixture.LostAcknowledgementConnection(
                session._connection, "ROLLBACK"
            )
            native = fault_session(connection, postgresql=self.placeholder == "%s")
            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                native.transactions.transaction() as scope,
            ):
                service(native).observe_unknown(
                    self.custody.custody_id,
                    "submission",
                    local_principal_id=self.owner,
                    expected_revision=self.custody.revision,
                    actor_id=LOCAL_OPERATOR_BINDING,
                    scope=scope,
                )
                raise ValueError("Synthetic owner failure")
            self.assertEqual(connection.dispatches, 1)
        self.assertEqual(self.read(), self.custody)

    def test_failed_projection_rolls_back_canonical_append(self):
        with (
            self.assertRaises(OriginCustodyError),
            self.storage.session() as session,
            session.transaction() as scope,
        ):
            updated = replace(self.custody, revision=2, unknown_phases=("submission",))
            event = session.events.append(
                event_type=ORIGIN_CUSTODY_CHANGED,
                source=ORIGIN_CUSTODY_SOURCE,
                actor_id=self.owner,
                payload=updated.payload(),
            )
            session.origin_attempts.update(
                replace(updated, source_event_id=event.id), expected_revision=99, scope=scope
            )
        self.assertEqual(self.read(), self.custody)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                sum(e.event_type == ORIGIN_CUSTODY_PREPARED for e in session.events.list_events()),
                1,
            )
            self.assertEqual(
                sum(e.event_type == ORIGIN_CUSTODY_CHANGED for e in session.events.list_events()), 0
            )


class SQLiteOriginAttemptTests(OriginAttemptContract, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()
        self.initialize_attempt()


class PostgreSQLOriginAttemptTests(OriginAttemptContract, fixture.PostgreSQLRestoreFixture):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.initial_history = session.history.current()
        self.storage = self.provider(self.initial_history)
        self.initialize_attempt()

    def test_foreign_namespace_and_stale_history_admission_refuse(self):
        with (
            self.assertRaises(ConversationStorageError),
            replace(self.storage, expected_store_id=identifier()).session(),
        ):
            self.fail("Foreign namespace was admitted")
        self.enroll()
        with self.assertRaises(CoreStorageUnavailable), self.storage.session():
            self.fail("Stale local history was admitted")

    def test_unowned_read_committed_cannot_read_custody(self):
        with self.storage.session() as session:
            session._connection.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
            try:
                with self.assertRaises(OriginCustodyError):
                    session.origin_attempts.get(
                        self.custody.custody_id, local_principal_id=self.owner
                    )
            finally:
                session._connection.execute("ROLLBACK")
