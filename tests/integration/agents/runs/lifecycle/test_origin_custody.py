"""Real local SQLite custody; synthetic service receipts do not prove transport.

The application separately verifies remote receipts and vault readback. These
tests exercise storage, CAS, context fencing and preservation across interruption.
"""

import sqlite3
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from types import SimpleNamespace

from branespace.data_layer.sqlite.agents.origin_custody.store import SQLiteOriginAttemptStore
from branespace.data_layer.sqlite.database.manager import connect_database
from branespace.kernel.domain.agents.runs.managed_execution import (
    ORIGIN_CUSTODY_CHANGED,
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
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.agent_runs.origin_custody import OriginAttemptCustodyRegistry
from tests.integration.substrate.branes import test_managed_contexts as context_fixture

identifier = context_fixture.identifier


class SyntheticReceiptOwner:
    """Explicit test proof owner, never a production receipt or status authority."""

    def __init__(self, assignment, *, disposition):
        self.assignment, self.disposition = assignment, disposition

    def require_disposition(self, custody, *, disposition, scope):
        if custody.assignment != self.assignment or disposition != self.disposition:
            raise OriginCustodyError("Synthetic receipt does not establish this disposition.")


class OriginCustodyTests(unittest.TestCase):
    def setUp(self):
        self.context_fixture = context_fixture.ManagedContextStorageTests()
        self.context_fixture.setUp()
        self.addCleanup(self.context_fixture.doCleanups)
        self.context = self.context_fixture.join()
        self.owner = self.context_fixture.local.principal_id
        configuration = self.context.configuration
        binding = PriorAttemptBinding(
            NodeAuthorityScope(
                configuration.store_id,
                configuration.history_id,
                configuration.context_id,
                self.context.remote_scope,
            ),
            identifier(),
            identifier(),
            identifier(),
            identifier(),
            "managed.agent.execution.evidence.v1",
        )
        self.preparation = OriginAttemptPreparation(
            self.context.context_id,
            self.context.revision,
            configuration.service_origin,
            binding,
            OriginCredentialReference(
                identifier(), "a" * 64, SecretRef("os", "synthetic-new-work")
            ),
            OriginCredentialReference(
                identifier(), "b" * 64, SecretRef("os", "synthetic-evidence")
            ),
            "sha256:" + "c" * 64,
        )
        origin = ManagedAgentRunOrigin(
            configuration.store_id,
            configuration.history_id,
            1,
            configuration.context_id,
            self.context.remote_scope.principal_id,
            self.context.remote_scope.private_space_id,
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
            "sha256:" + "d" * 64,
            "sha256:" + "e" * 64,
            "sha256:" + "f" * 64,
            identifier(),
            100,
            identifier(),
            1,
        )
        self.custody = self.prepare()

    def participants(self, connection):
        base = self.context_fixture.participants(connection)
        attempts = SQLiteOriginAttemptStore(connection, transactions=base.transactions)
        return SimpleNamespace(
            **vars(base),
            attempts=attempts,
            custody_service=OriginAttemptCustodyRegistry(
                attempts=attempts,
                registry=base.registry,
                events=base.events,
                transactions=base.transactions,
            ),
        )

    @contextmanager
    def transaction(self):
        with closing(connect_database(self.context_fixture.path)) as connection:
            tx = self.participants(connection)
            with tx.transactions.transaction() as scope:
                tx.scope = scope
                yield tx

    def prepare(self, *, preparation=None, vault_confirmed=True):
        with self.transaction() as tx:
            return tx.custody_service.record_prepared(
                self.preparation if preparation is None else preparation,
                local_principal_id=self.owner,
                vault_confirmed=vault_confirmed,
                actor_id=LOCAL_OPERATOR_BINDING,
                scope=tx.scope,
            )

    def call(self, method, *args, **kwargs):
        with self.transaction() as tx:
            self.custody = getattr(tx.custody_service, method)(
                self.custody.custody_id,
                *args,
                local_principal_id=self.owner,
                expected_revision=self.custody.revision,
                actor_id=LOCAL_OPERATOR_BINDING,
                scope=tx.scope,
                **kwargs,
            )
        return self.custody

    def enter_engine(self):
        self.call("assign", self.assignment)
        self.call("mark_engine_entered")

    def observe_dispatch(self):
        self.enter_engine()
        child = identifier()
        self.call("mark_model_start_requested", child)
        self.dispatch = OriginModelDispatchObservation(
            child,
            identifier(),
            101,
            identifier(),
            102,
            self.assignment.retained_authority_id,
            self.assignment.retained_authority_revision,
        )
        self.call("record_model_dispatch", self.dispatch)

    def leave_context(self):
        with self.transaction() as tx:
            return tx.service.leave(
                self.context.context_id,
                local_principal_id=self.owner,
                expected_revision=self.context.revision,
                actor_id=LOCAL_OPERATOR_BINDING,
                scope=tx.scope,
            )

    def test_prepared_metadata_survives_restart_without_remote_execution_mirrors(self):
        self.assertEqual(self.prepare(), self.custody)
        with self.transaction() as tx:
            self.assertEqual(
                tx.attempts.list_unresolved(local_principal_id=self.owner), (self.custody,)
            )
            self.assertEqual(tx.connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)
            self.assertEqual(
                tx.attempts.find_attempt(self.preparation, local_principal_id=self.owner),
                self.custody,
            )
            self.assertEqual(
                self.custody.preparation.evidence_credential.secret_ref,
                SecretRef("os", "synthetic-evidence"),
            )

    def test_full_phase_order_and_exact_settlement_preserve_references(self):
        self.observe_dispatch()
        self.call("mark_model_effect_entered")
        settled = self.call(
            "settle", owner=SyntheticReceiptOwner(self.assignment, disposition="settled")
        )
        self.assertEqual(settled.custody_state, "settled")
        self.assertTrue(settled.engine_entered and settled.model_effect_entered)
        self.assertEqual(settled.preparation, self.preparation)
        with self.transaction() as tx:
            self.assertEqual(tx.attempts.list_unresolved(local_principal_id=self.owner), ())
            self.assertEqual(
                tx.attempts.get(settled.custody_id, local_principal_id=self.owner), settled
            )
        with self.assertRaises(OriginCustodyError):
            self.call("mark_engine_entered")

    def test_lost_submission_ack_remains_unresolved_and_cannot_assign_or_execute(self):
        self.call("observe_unknown", "submission")
        with self.assertRaises(OriginCustodyError):
            self.call("assign", self.assignment)
        with self.assertRaises(OriginCustodyError):
            self.call("mark_engine_entered")
        self.leave_context()
        with self.transaction() as tx:
            self.assertEqual(
                tx.attempts.list_unresolved(local_principal_id=self.owner), (self.custody,)
            )

    def test_unconfirmed_vault_custody_cannot_assign_until_trusted_readback(self):
        other = replace(
            self.preparation,
            binding=replace(
                self.preparation.binding, operation_id=identifier(), attempt_id=identifier()
            ),
        )
        self.custody = self.prepare(preparation=other, vault_confirmed=False)
        assignment = replace(
            self.assignment,
            origin=replace(
                self.assignment.origin,
                operation_id=other.binding.operation_id,
                attempt_id=other.binding.attempt_id,
            ),
        )
        with self.assertRaises(OriginCustodyError):
            self.call("assign", assignment)
        self.call("confirm_vault")
        self.call("assign", assignment)
        self.assertTrue(self.custody.vault_confirmed)

    def test_context_leave_blocks_new_effect_and_rejoin_does_not_refresh_old_authority(self):
        self.call("assign", self.assignment)
        left = self.leave_context()
        with self.assertRaises(OriginCustodyError):
            self.call("mark_engine_entered")
        with self.transaction() as tx:
            tx.service.rejoin(
                self.context.context_id,
                local_principal_id=self.owner,
                configuration=self.context.configuration,
                remote_scope=self.context.remote_scope,
                expected_revision=left.revision,
                actor_id=LOCAL_OPERATOR_BINDING,
                scope=tx.scope,
            )
        with self.assertRaises(OriginCustodyError):
            self.call("mark_engine_entered")

    def test_evidence_observation_after_leave_preserves_uncertain_effect(self):
        self.observe_dispatch()
        self.call("mark_model_effect_entered")
        self.leave_context()
        self.call("observe_unknown", "evidence")
        self.assertTrue(self.custody.model_effect_entered)
        self.assertEqual(self.custody.custody_state, "unresolved")
        with self.transaction() as tx:
            self.assertEqual(
                tx.attempts.get(self.custody.custody_id, local_principal_id=self.owner),
                self.custody,
            )

    def test_lost_model_start_ack_cannot_enter_physical_membrane(self):
        self.enter_engine()
        self.call("mark_model_start_requested", identifier())
        self.call("observe_unknown", "model_start")
        with self.assertRaises(OriginCustodyError):
            self.call("mark_model_effect_entered")
        self.assertFalse(self.custody.model_effect_entered)

    def test_exact_assignment_dispatch_and_one_time_membranes(self):
        wrong = replace(
            self.assignment, origin=replace(self.assignment.origin, attempt_id=identifier())
        )
        with self.assertRaises(OriginCustodyError):
            self.call("assign", wrong)
        self.observe_dispatch()
        with self.assertRaises(OriginCustodyError):
            self.call(
                "record_model_dispatch", replace(self.dispatch, retained_authority_id=identifier())
            )
        with self.assertRaises(OriginCustodyError):
            self.call("mark_engine_entered")
        self.call("mark_model_effect_entered")
        with self.assertRaises(OriginCustodyError):
            self.call("mark_model_effect_entered")

    def test_disposition_requires_owner_and_never_claims_remote_settlement(self):
        self.call("observe_unknown", "submission")
        with self.assertRaises(OriginCustodyError):
            self.call(
                "dispose", owner=SyntheticReceiptOwner(self.assignment, disposition="settled")
            )
        self.call("dispose", owner=SyntheticReceiptOwner(None, disposition="disposed"))
        self.assertEqual(self.custody.custody_state, "disposed")
        self.assertEqual(self.custody.unknown_phases, ("submission",))
        self.assertIsNone(self.custody.assignment)

    def test_missing_projection_is_detected_by_lookup_and_unresolved_inspection(self):
        with self.transaction() as tx:
            tx.connection.execute(
                "DELETE FROM origin_attempt_custody WHERE custody_id = ?",
                (self.custody.custody_id,),
            )
        with self.assertRaises(OriginCustodyError):
            self.prepare()
        with self.assertRaises(OriginCustodyError), self.transaction() as tx:
            tx.attempts.list_unresolved(local_principal_id=self.owner)

    def test_stale_projection_cannot_erase_uncertainty(self):
        with self.transaction() as tx:
            original = tx.connection.execute(
                "SELECT * FROM origin_attempt_custody WHERE custody_id = ?",
                (self.custody.custody_id,),
            ).fetchone()
        self.call("observe_unknown", "submission")
        with self.transaction() as tx:
            tx.connection.execute(
                "UPDATE origin_attempt_custody SET payload_json = ?, revision = ?, "
                "source_event_id = ? WHERE custody_id = ?",
                (
                    original["payload_json"],
                    original["revision"],
                    original["source_event_id"],
                    self.custody.custody_id,
                ),
            )
        with self.assertRaises(OriginCustodyError), self.transaction() as tx:
            tx.attempts.get(self.custody.custody_id, local_principal_id=self.owner)

    def test_projection_failure_rolls_back_observation_and_foreign_scope_denies(self):
        with self.transaction() as tx:
            tx.connection.execute(
                "CREATE TRIGGER fail_origin BEFORE UPDATE ON origin_attempt_custody "
                "BEGIN SELECT RAISE(ABORT, 'synthetic'); END"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.call("observe_unknown", "submission")
        with self.transaction() as tx:
            self.assertFalse(
                any(event.event_type == ORIGIN_CUSTODY_CHANGED for event in tx.events.list_events())
            )
        with (
            self.transaction() as left,
            closing(connect_database(self.context_fixture.path)) as connection,
        ):
            right = self.participants(connection)
            with self.assertRaises(TransactionScopeError):
                right.custody_service.observe_unknown(
                    self.custody.custody_id,
                    "submission",
                    local_principal_id=self.owner,
                    expected_revision=self.custody.revision,
                    actor_id=LOCAL_OPERATOR_BINDING,
                    scope=left.scope,
                )

    def test_unknown_engine_entry_commit_never_authorizes_repeated_entry(self):
        self.call("assign", self.assignment)

        class LostAcknowledgement(sqlite3.Connection):
            def execute(self, statement, parameters=()):
                result = super().execute(statement, parameters)
                if statement == "COMMIT":
                    raise sqlite3.OperationalError("synthetic lost acknowledgement")
                return result

        with closing(
            sqlite3.connect(
                self.context_fixture.path, isolation_level=None, factory=LostAcknowledgement
            )
        ) as connection:
            connection.row_factory = sqlite3.Row
            tx = self.participants(connection)
            with (
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                tx.transactions.transaction() as scope,
            ):
                tx.custody_service.mark_engine_entered(
                    self.custody.custody_id,
                    local_principal_id=self.owner,
                    expected_revision=self.custody.revision,
                    actor_id=LOCAL_OPERATOR_BINDING,
                    scope=scope,
                )
        with self.transaction() as tx:
            self.custody = tx.attempts.get(self.custody.custody_id, local_principal_id=self.owner)
        self.assertTrue(self.custody.engine_entered)
        with self.assertRaises(OriginCustodyError):
            self.call("mark_engine_entered")
