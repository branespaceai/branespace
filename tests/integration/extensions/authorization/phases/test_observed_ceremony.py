"""Real current projection transitions inside a precisely owned observation."""

import unittest
from contextlib import contextmanager
from dataclasses import replace
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.ceremony.acquisition import (
    current as queries,
)
from branespace.data_layer.common.authorization_journal.phase.facts import CeremonyPhaseFacts
from branespace.data_layer.common.authorization_journal.source.inputs import CurrentSourceInputs
from branespace.data_layer.common.transactions.admission import CurrentStorageObservation
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.substrate.connections import ConnectionStatus
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStoreIdentity
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.extensions.authorization.discovery import test_discovery_attempt as scenario
from tests.integration.extensions.authorization.lifecycle import (
    test_ceremony_journal as journal_fixture,
)
from tests.integration.extensions.authorization.lifecycle import (
    test_refresh as refresh_fixture,
)


class ObservedCeremonyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        journal_fixture.CeremonyJournalTests.setUpClass()
        cls.addClassCleanup(journal_fixture.CeremonyJournalTests.doClassCleanups)

    def setUp(self):
        self.fixture = journal_fixture.CeremonyJournalTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.prepare()
        self.database, self.store = self.fixture.database, self.fixture.store
        self.owner, self.transactions = self.store._projection, self.fixture.transactions
        self.auth = self.fixture.operation.payload["authorization_id"]
        connection, revision = self.store._connection_store().get_active_with_event_revision(
            self.fixture.operation.payload["connection_id"]
        )
        self.inputs = CurrentSourceInputs(None, connection, revision, None, None)
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "1" * 64)
        self.observation = CurrentStorageObservation(
            CoreHistoryAdmission(identity, identity.history_id),
            None,
            ProfilePreparationChangeCursor(
                identity.store_id, identity.history_id, 0, None, None, None
            ),
        )

    def facts(self):
        rows, events, graph = queries.load(
            self.auth,
            read=self.owner._read,
            event=self.owner._event,
            bind=self.owner._bind,
            dialect="sqlite",
        )
        return CeremonyPhaseFacts.from_records(
            storage_observation=self.observation,
            rows=rows,
            events=events,
            graph_facts=graph,
            inputs=self.inputs,
        )

    @contextmanager
    def phase(self, scope=None):
        if scope is None:
            self.database.execute("BEGIN")
        session = SimpleNamespace(_connection=self.database, transactions=self.transactions)
        phase = StorageObservationPhase(
            session=session,
            scope=scope,
            observation=self.observation,
            observe=lambda: (
                self.database.total_changes,
                self.database.execute("PRAGMA schema_version").fetchone()[0],
            ),
            active=lambda: self.database.in_transaction,
        )
        self.transactions._storage_phase = phase
        try:
            yield phase
            phase.finish()
        finally:
            self.transactions._storage_phase = None
            phase.close()
            if scope is None:
                self.database.rollback()

    def test_seeded_reads_are_pure_and_discarded_on_phase_exit(self):
        expected = self.store.get_current(self.auth)
        with (
            self.phase(),
            self.store.observe_current_facts(self.facts()),
            patch.object(self.owner, "_read", side_effect=AssertionError("nested SQL")),
            patch.object(self.store, "_snapshot", side_effect=AssertionError("nested snapshot")),
        ):
            for _ in range(5):
                self.assertEqual(self.store.get_current(self.auth), expected)
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.store.get_current(str(uuid4()))
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.store._require_refresh_grant(authority={})
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.store.require_recipient_current("sha256:" + "1" * 64)
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.store.get_authorization(self.auth)
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.owner._audit_state(self.auth)
        self.assertEqual(self.owner._entries, {})
        with (
            patch.object(
                self.owner, "_read", side_effect=AssertionError("fresh SQL required")
            ) as read,
            self.assertRaises(AuthorizationCeremonyUnavailable),
        ):
            self.owner.current(self.auth)
        read.assert_called_once()

    def test_equal_observation_copy_and_escaped_closed_phase_are_rejected(self):
        with self.assertRaises(TransactionScopeError), self.phase() as phase:
            facts = self.facts()
            with (
                self.assertRaises(AuthorizationCeremonyUnavailable),
                self.store.observe_current_facts(
                    replace(facts, storage_observation=replace(self.observation))
                ),
            ):
                self.fail("foreign observation accepted")
            with self.store.observe_current_facts(facts):
                phase.close()
                with self.assertRaises(TransactionScopeError):
                    self.store.get_current(self.auth)
            # A closed phase's final confirmation is deliberately rejected too.

    def test_observed_connection_is_pure_and_discarded_on_phase_exit(self):
        with (
            self.phase(),
            self.store.observe_current_facts(self.facts()),
            patch.object(self.store, "_connection_store", side_effect=AssertionError("SQL getter")),
        ):
            for _ in range(5):
                self.assertIs(
                    self.store.require_current_connection(self.fixture.operation),
                    self.inputs.connection,
                )
        self.assertIsNone(self.owner._observed_inputs)
        with (
            patch.object(
                self.store, "_connection_store", side_effect=AssertionError("fresh getter")
            ) as getter,
            self.assertRaisesRegex(AssertionError, "fresh getter"),
        ):
            self.store.require_current_connection(self.fixture.operation)
        getter.assert_called_once()

    def test_missing_disabled_or_mismatched_observed_connection_never_falls_back(self):
        current = self.inputs.connection
        invalid = (
            None,
            replace(self.inputs, connection=None),
            replace(
                self.inputs,
                connection=replace(
                    current, status=ConnectionStatus.DISABLED, disabled_at=current.updated_at
                ),
            ),
            replace(self.inputs, connection=replace(current, connection_id="conn_" + uuid4().hex)),
            replace(self.inputs, connection_revision=True),
            replace(self.inputs, connection_revision=0),
            replace(self.inputs, connection_revision=2**63),
            replace(self.inputs, connection_revision=self.inputs.connection_revision + 1),
            replace(
                self.inputs,
                connection=replace(current, settings={"endpoint": "https://changed.example/mcp"}),
            ),
        )
        for index, inputs in enumerate(invalid):
            with (
                self.subTest(index=index),
                self.phase(),
                self.store.observe_current_facts(replace(self.facts(), inputs=inputs)),
                patch.object(
                    self.store, "_connection_store", side_effect=AssertionError("SQL fallback")
                ),
                self.assertRaises(
                    (AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)
                ),
            ):
                self.store.require_current_connection(self.fixture.operation)

    def test_connection_bridge_is_identical_across_all_adapters(self):
        adapter_types = (
            ("sqlite.governance.authorizations.ceremonies", "SQLite"),
            ("postgresql.tools.authorization_ceremonies", "PostgreSQL"),
            ("oracle.tools.authorization_ceremonies", "Oracle"),
            ("mysql.tools.authorization_ceremonies", "MySQL"),
            ("sqlserver.tools.authorization_ceremonies", "SQLServer"),
        )
        result = self.inputs.connection, self.inputs.connection_revision
        connection_id = self.inputs.connection.connection_id
        for module, name in adapter_types:
            store_type = getattr(
                import_module("branespace.data_layer." + module),
                name + "AuthorizationCeremonyStore",
            )
            with self.subTest(adapter=name):
                observed = Mock(return_value=result)
                getter = Mock(side_effect=AssertionError("unexpected connection getter"))
                store = SimpleNamespace(
                    _projection=SimpleNamespace(observed_connection=observed),
                    _connection_store=getter,
                )
                self.assertEqual(store_type._current_connection(store, connection_id), result)
                observed.assert_called_once_with(connection_id)
                getter.assert_not_called()
                observed.side_effect = AuthorizationCeremonyUnavailable
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    store_type._current_connection(store, connection_id)
                getter.assert_not_called()
                observed.side_effect, observed.return_value = None, None
                connection_store = Mock()
                connection_store.get_active_with_event_revision.return_value = result
                getter.side_effect, getter.return_value = None, connection_store
                self.assertEqual(store_type._current_connection(store, connection_id), result)
                connection_store.get_active_with_event_revision.assert_called_once_with(
                    connection_id
                )

    def test_unacknowledged_dml_cannot_escape_read_phase(self):
        with (
            self.assertRaises(TransactionScopeError),
            self.phase(),
            self.store.observe_current_facts(self.facts()),
        ):
            self.database.execute("UPDATE connections SET display_name='foreign mutation'")
            # A pure local value is usable only after phase exit confirms it.
            self.store.get_current(self.auth)
        self.assertEqual(self.owner._entries, {})

    def test_nested_commands_publish_complete_only_at_outer_phase_exit(self):
        with self.transactions.transaction() as scope, self.phase(scope):
            with self.store.observe_current_facts(self.facts()):
                approved = self.store.decide(
                    scope=scope, expected=self.fixture.approval, successor="approved"
                )
                self.assertEqual(self.store.get_current(self.auth), approved)
                self.assertEqual(
                    self.database.execute(
                        "SELECT complete FROM oauth_ceremony_heads WHERE authorization_id=?",
                        (self.auth,),
                    ).fetchone()[0],
                    0,
                )
            self.assertEqual(
                self.database.execute(
                    "SELECT complete FROM oauth_ceremony_heads WHERE authorization_id=?",
                    (self.auth,),
                ).fetchone()[0],
                1,
            )
        self.assertEqual(self.store.get_current(self.auth), approved)

    def test_foreign_dml_before_nested_command_is_rejected_and_rolled_back(self):
        before = self.store.get_current(self.auth)
        with (
            self.assertRaises(AuthorizationCeremonyUnavailable),
            self.transactions.transaction() as scope,
            self.phase(scope),
            self.store.observe_current_facts(self.facts()),
        ):
            self.database.execute("UPDATE connections SET display_name='foreign mutation'")
            self.store.decide(scope=scope, expected=self.fixture.approval, successor="approved")
        self.assertEqual(self.store.get_current(self.auth), before)

    def test_callback_write_then_rollback_invalidates_phase(self):
        def callback(*args):
            self.database.execute("SAVEPOINT adversarial_callback")
            self.database.execute("UPDATE connections SET display_name='foreign mutation'")
            self.database.execute("ROLLBACK TO SAVEPOINT adversarial_callback")
            self.database.execute("RELEASE SAVEPOINT adversarial_callback")

        before = self.store.get_current(self.auth)
        with (
            self.assertRaises(AuthorizationCeremonyUnavailable),
            self.transactions.transaction() as scope,
            self.phase(scope),
            self.store.observe_current_facts(self.facts()),
            patch.object(self.store, "_decision", callback),
        ):
            self.store.decide(scope=scope, expected=self.fixture.approval, successor="approved")
        self.assertEqual(self.store.get_current(self.auth), before)

    def test_writer_entry_rejects_dml_before_observed_facts_are_released(self):
        before = self.store.get_current(self.auth)
        with (
            self.assertRaises(TransactionScopeError),
            self.transactions.transaction() as scope,
            self.phase(scope),
        ):
            facts = self.facts()
            self.database.execute("UPDATE connections SET display_name='foreign mutation'")
            with self.store.observe_current_facts(facts):
                self.fail("Changed writer released observed facts")
        self.assertEqual(self.store.get_current(self.auth), before)

    def test_writer_exit_rejects_raw_dml_after_the_last_nested_command(self):
        before = self.store.get_current(self.auth)
        with (
            self.assertRaises(TransactionScopeError),
            self.transactions.transaction() as scope,
            self.phase(scope),
            self.store.observe_current_facts(self.facts()),
        ):
            self.store.decide(scope=scope, expected=self.fixture.approval, successor="approved")
            self.database.execute("SAVEPOINT after_command")
            self.database.execute("UPDATE connections SET display_name='foreign mutation'")
            self.database.execute("ROLLBACK TO SAVEPOINT after_command")
            self.database.execute("RELEASE SAVEPOINT after_command")
        self.assertEqual(self.store.get_current(self.auth), before)


class RefreshEqualityEvidenceTests(scenario.OAuthDiscoveryScenario, unittest.TestCase):
    initial = refresh_fixture.OAuthRefreshTests.initial
    refresh = refresh_fixture.OAuthRefreshTests.refresh

    def test_complete_refresh_consumes_only_exact_live_context_equalities(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection import owner
        from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
            AuthorizationCustodySnapshot,
        )

        class Impostor:
            def __getattribute__(self, name):
                raise AssertionError("An equality participant was executed")

            def __eq__(self, other):
                raise AssertionError("An equality participant was executed")

        before, vault = self.initial()
        seen, candidate_proofs, examined = [], [], set()

        def observing(name, original):
            def checked(builder, proof, scope, *values):
                phase = builder._phase
                witness_name = "_witness" if hasattr(phase, "_witness") else "checkpoint"
                with patch.object(
                    phase, witness_name, wraps=getattr(phase, witness_name)
                ) as witness:
                    original(builder, proof, scope, *values)
                    witness.assert_not_called()
                if (name, id(proof)) in examined:
                    return
                examined.add((name, id(proof)))
                seen.append((name, builder, proof, scope, values))
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    original(builder, replace(proof), scope, *values)
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    original(builder, proof, object(), *values)
                other_context = owner._RefreshEvidenceBuilder(
                    builder._owner, phase, builder._authorization_id
                )
                with (
                    patch.object(builder._owner, "_observed_evidence", other_context),
                    self.assertRaises(AuthorizationCeremonyUnavailable),
                ):
                    original(builder, proof, scope, *values)
                if name == "require_custody":
                    fake = AuthorizationCustodySnapshot(Impostor(), Impostor())
                    with self.assertRaises(AuthorizationCeremonyUnavailable):
                        builder.custody_evidence(fake, values[1], values[2])
                    with self.assertRaises(AuthorizationCeremonyUnavailable):
                        original(builder, proof, scope, fake, *values[1:])
                    with self.assertRaises(AuthorizationCeremonyUnavailable):
                        builder._owner._journal.observe_custody(
                            scope=scope,
                            expected=fake,
                            successor=values[1],
                            operation_id=proof.operation_id,
                            evidence_digest=values[2],
                            require_evidence=proof,
                        )
                elif name == "require_result":
                    with self.assertRaises(AuthorizationCeremonyConflict):
                        original(builder, proof, scope, Impostor(), values[1])
                    with self.assertRaises(AuthorizationCeremonyConflict):
                        original(builder, proof, scope, values[0], "sha256:" + "9" * 64)
                else:
                    with self.assertRaises(AuthorizationCeremonyConflict):
                        original(builder, proof, scope, Impostor())
                    current = builder._owner.current(builder._authorization_id)
                    operation = next(
                        op
                        for op in current.operations
                        if op.record.payload["operation_id"] == proof.operation_id
                    )
                    with self.assertRaises(AuthorizationCeremonyConflict):
                        builder._owner._journal.validate_candidate(
                            scope=scope,
                            expected_operation=operation,
                            candidate=Impostor(),
                            require_evidence=proof,
                        )
                    with self.assertRaises(AuthorizationCeremonyConflict):
                        builder._owner._journal.validate_candidate(
                            scope=scope,
                            expected_operation=Impostor(),
                            candidate=Impostor(),
                            require_evidence=proof,
                        )
                    if candidate_proofs:
                        with self.assertRaises(AuthorizationCeremonyUnavailable):
                            original(builder, candidate_proofs[0], scope, *values)
                    candidate_proofs.append(proof)

            return checked

        builder_type = owner._RefreshEvidenceBuilder
        methods = ("require_result", "require_custody", "require_candidate")
        with (
            self.network(
                (
                    {
                        "access_token": "synthetic-equality-refresh",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            patch.object(
                builder_type, methods[0], observing(methods[0], getattr(builder_type, methods[0]))
            ),
            patch.object(
                builder_type, methods[1], observing(methods[1], getattr(builder_type, methods[1]))
            ),
            patch.object(
                builder_type, methods[2], observing(methods[2], getattr(builder_type, methods[2]))
            ),
        ):
            after = self.refresh(before, vault)
        self.assertEqual(after.lifecycle.state, "ready")
        self.assertEqual(after.pointer_revision, before.pointer_revision + 1)
        self.assertCountEqual(
            [item[0] for item in seen],
            ["require_result", "require_custody", "require_candidate", "require_candidate"],
        )
        for name, builder, proof, scope, values in seen:
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                getattr(builder_type, name)(builder, proof, scope, *values)
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                builder.candidate_evidence(Impostor(), "sha256:" + "1" * 64)


class ClosedRefreshOwnerTests(scenario.OAuthDiscoveryScenario, unittest.TestCase):
    initial = refresh_fixture.OAuthRefreshTests.initial
    refresh = refresh_fixture.OAuthRefreshTests.refresh

    def test_rejected_validation_rolls_back_the_same_transactions_written_custody(self):
        from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
            SQLiteAuthorizationCeremonyStore,
        )

        class SimulatedProcessExit(BaseException):
            pass

        previous, vault = self.initial()
        with (
            self.network(
                (
                    dict(
                        access_token="synthetic-atomic-candidate",
                        token_type="Bearer",
                        expires_in=3600,
                    ),
                )
            ),
            patch.object(
                SQLiteAuthorizationCeremonyStore,
                "validate_candidate",
                side_effect=SimulatedProcessExit,
            ),
            self.assertRaises(SimulatedProcessExit),
        ):
            self.refresh(previous, vault)
        interrupted = self.inspect()
        self.assertEqual(interrupted.lifecycle.state, "refreshing")
        self.assertEqual(interrupted.pointer, previous.pointer)
        self.assertEqual(interrupted.custody[-1].state.status, "reserved")
        self.assertEqual(interrupted.validations, previous.validations)
        self.assertEqual(len(self.sockets), 1)
        self.assertEqual(len(vault.values), 2)

    def test_unconfirmed_candidate_commit_keeps_both_records_without_publication_or_retry(self):
        from branespace.app.services.governance.authorizations.lifecycle.refresh import (
            OAuthRefreshOutcomeUnknown,
            OAuthRefreshUnavailable,
        )
        from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
            SQLiteAuthorizationCeremonyStore,
        )
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        previous, vault = self.initial()
        armed = [False]
        validate = SQLiteAuthorizationCeremonyStore.validate_candidate
        transaction = SQLiteUnitOfWork.transaction

        def validated(store, **kwargs):
            result = validate(store, **kwargs)
            armed[0] = True
            return result

        @contextmanager
        def lost_ack(manager, **kwargs):
            with transaction(manager, **kwargs) as scope:
                yield scope
            if armed[0]:
                armed[0] = False
                raise TransactionCommitOutcomeUnknownError("synthetic_candidate_ack_lost")

        with (
            self.network(
                (
                    dict(
                        access_token="synthetic-unknown-candidate",
                        token_type="Bearer",
                        expires_in=3600,
                    ),
                )
            ),
            patch.object(SQLiteAuthorizationCeremonyStore, "validate_candidate", validated),
            patch.object(SQLiteUnitOfWork, "transaction", lost_ack),
            self.assertRaises(OAuthRefreshOutcomeUnknown),
        ):
            self.refresh(previous, vault)
        interrupted = self.inspect()
        self.assertEqual(interrupted.lifecycle.state, "refreshing")
        self.assertEqual(interrupted.pointer, previous.pointer)
        self.assertEqual(interrupted.custody[-1].state.status, "written")
        self.assertEqual(len(interrupted.validations), len(previous.validations) + 1)
        with self.assertRaises(OAuthRefreshUnavailable):
            self.refresh(previous, vault)
        self.assertEqual(len(self.sockets), 1)

    def test_fixed_dispatch_rejects_executable_participants_and_expires_its_owner(self):
        from branespace.data_layer.common.authorization_journal.phase import closed

        before, vault = self.initial()
        calls, phases = [], []
        original = closed.ClosedRefreshPhase.run_internal

        def unexpected(*args, **kwargs):
            calls.append("executed")

        def inspected(phase, scope, callback, args, kwargs):
            if phase not in phases:
                phases.append(phase)
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                original(phase, scope, unexpected, (), {})
            return original(phase, scope, callback, args, kwargs)

        with (
            self.network(
                (
                    dict(
                        access_token="synthetic-closed-refresh",
                        token_type="Bearer",
                        expires_in=3600,
                    ),
                )
            ),
            patch.object(closed.ClosedRefreshPhase, "run_internal", inspected),
        ):
            current = self.refresh(before, vault)
        self.assertEqual(current.lifecycle.state, "ready")
        self.assertEqual(current.pointer_revision, before.pointer_revision + 1)
        self.assertEqual(calls, [])
        self.assertTrue(phases, "Refresh did not use the closed transition owner")
        for phase in phases:
            with self.assertRaises(TransactionScopeError):
                phase.finish()

    def test_precommit_write_rolled_back_to_savepoint_still_aborts_the_transition(self):
        from branespace.data_layer.common.authorization_journal.phase import closed

        before, vault = self.initial()
        original, seen = closed.execute_transition, []

        def attempted(owner, request, *, environment, confirm):
            def changing(facts):
                connection = owner._session._connection
                connection.execute("SAVEPOINT unexpected_confirmation")
                connection.execute("UPDATE connections SET display_name='unexpected participant'")
                connection.execute("ROLLBACK TO SAVEPOINT unexpected_confirmation")
                connection.execute("RELEASE SAVEPOINT unexpected_confirmation")
                seen.append(request)
                return confirm(facts)

            return original(owner, request, environment=environment, confirm=changing)

        with (
            patch.object(closed, "execute_transition", attempted),
            self.assertRaises(RuntimeError),
        ):
            self.refresh(before, vault)
        self.assertEqual(len(seen), 1)
        current = self.inspect()
        self.assertEqual(current.pointer, before.pointer)
        self.assertEqual(current.lifecycle, before.lifecycle)
        self.assertEqual(current.operations, before.operations)


class RecipientPhaseRowsTests(unittest.TestCase):
    setUpClass = classmethod(ObservedCeremonyTests.setUpClass.__func__)
    setUp = ObservedCeremonyTests.setUp
    phase = ObservedCeremonyTests.phase

    @contextmanager
    def recipient_statements(self):
        statements = []
        self.database.set_trace_callback(
            lambda sql: statements.append(sql) if "FROM oauth_recipient_rejections" in sql else None
        )
        try:
            yield statements
        finally:
            self.database.set_trace_callback(None)

    def rejection(self, binding):
        event = self.database.execute(
            "SELECT id FROM events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()[0]
        self.database.execute(
            "INSERT INTO oauth_recipient_rejections(binding_digest,source_event_id) VALUES (?,?)",
            (binding, event),
        )

    def test_repeated_recipient_check_reads_one_raw_row_per_phase(self):
        binding = "sha256:" + "4" * 64
        with self.recipient_statements() as statements:
            with self.phase():
                self.store.require_recipient_current(binding)
                self.store.require_recipient_current(binding)
                self.assertEqual(len(statements), 1)
            with self.phase():
                self.store.require_recipient_current(binding)
                self.assertEqual(len(statements), 2)

    def test_new_phase_observes_rejection_and_rechecks_denial_on_each_call(self):
        binding = "sha256:" + "4" * 64
        with self.phase():
            self.store.require_recipient_current(binding)
        with self.transactions.transaction():
            self.rejection(binding)
        with self.recipient_statements() as statements, self.phase():
            for _ in range(2):
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    self.store.require_recipient_current(binding)
            self.assertEqual(len(statements), 1)
            self.store.require_recipient_current("sha256:" + "5" * 64)
            self.assertEqual(len(statements), 2)

    def test_mutated_phase_cannot_reuse_prior_recipient_absence(self):
        binding = "sha256:" + "4" * 64
        with self.assertRaises(TransactionScopeError), self.phase():
            self.store.require_recipient_current(binding)
            self.rejection(binding)
            # The ordinary owner rereads the changed row, and its enclosing
            # phase still refuses the unacknowledged mutation on release.
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.store.require_recipient_current(binding)
        # The unacknowledged write rolls back and the next phase reads again.
        with self.recipient_statements() as statements, self.phase():
            self.store.require_recipient_current(binding)
            self.assertEqual(len(statements), 1)

    def test_writer_mutation_rereads_recipient_row_and_refuses_release(self):
        binding = "sha256:" + "4" * 64
        with (
            self.recipient_statements() as statements,
            self.assertRaises(TransactionScopeError),
            self.transactions.transaction() as scope,
            self.phase(scope),
        ):
            self.store.require_recipient_current(binding)
            self.rejection(binding)
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.store.require_recipient_current(binding)
            self.assertEqual(len(statements), 2)


if __name__ == "__main__":
    unittest.main()
