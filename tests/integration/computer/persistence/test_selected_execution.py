"""Direct execution uses one supplied transactional storage contract."""

import base64
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.computer_executions.persistence import operations as app
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeState as State,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationState as Preparation,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerExecutionPersistenceError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.substrate.persistence import test_conversation_storage as storage
from tests.support.computer.persistence import facts
from tests.support.computer.persistence.scenarios import ComputerExecutionScenario


class SelectedComputerContract:
    @contextmanager
    def evidence(self):
        with self.provider.session() as session:
            scenario = ComputerExecutionScenario()
            scenario.assertEqual = self.assertEqual
            scenario.store = session.computer_executions
            scenario.transactions = session
            scenario.events = session.events
            yield scenario

    def test_intent_and_terminal_survive_reconstructed_provider(self):
        with self.evidence() as proof:
            prepared = proof._prepare(facts._prepared_challenge(801))
            approved = proof._approve(prepared, now=facts.ONE_MINUTE_LATER)
            _, _, operation, intent = proof._record_intent(
                approved,
                authority_id=facts._uuid(801001),
                operation_id=facts._uuid(801002),
                recorded_at=facts.ONE_MINUTE_LATER,
            )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            inspection = session.computer_executions.inspect_operation(operation.operation_id)
            self.assertEqual(inspection.operation, operation)
            self.assertFalse(inspection.terminal_present)
            self.assertEqual(
                session.computer_executions.list_quarantining_operations(), (operation,)
            )
            self.assertEqual(
                session.computer_quarantine.list_quarantining_physical_resource_lock_ids(),
                (operation.physical_resource_lock_id,),
            )
        with self.evidence() as proof:
            terminal, _ = proof._terminalize(operation, intent, recorded_at=facts.TWO_MINUTES_LATER)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            inspection = session.computer_executions.inspect_operation(operation.operation_id)
            self.assertTrue(inspection.terminal_present)
            self.assertEqual(inspection.operation, terminal)
            self.assertEqual(
                session.computer_quarantine.list_quarantining_physical_resource_lock_ids(), ()
            )

    def prepared(self, value=901, **options):
        challenge = facts._prepared_challenge(value, **options)
        result = app.prepare_durable_challenge(
            app_home=self.home,
            storage_provider=self.provider,
            challenge=challenge,
            now=challenge.issued_at,
        )
        self.assertIs(result.state, Preparation.PREPARED)
        return challenge

    def approved(self, value=901, **options):
        challenge = self.prepared(value, **options)
        result = app.apply_presenter_decision(
            app_home=self.home,
            storage_provider=self.provider,
            expected=challenge,
            presenter_approved=True,
            transitioned_at=facts.ONE_MINUTE_LATER,
        )
        return result.receipt.challenge

    def t1(self, approved, *, provider=None):
        limits, policy, binding = facts._PROVENANCE_BY_CHALLENGE_ID[approved.challenge_id]
        return app.persist_t1(
            app_home=self.home,
            storage_provider=self.provider if provider is None else provider,
            approved_challenge=approved,
            authority_id=facts._uuid(902001),
            operation_id=facts._uuid(902002),
            binding=binding,
            policy=policy,
            limits=limits,
            recorded_at=facts.ONE_MINUTE_LATER,
            http_idempotency=None,
        )

    def test_same_second_concurrent_approval_has_one_winner(self):
        challenge = self.prepared()

        def approve(_):
            return app.apply_presenter_decision(
                app_home=self.home,
                storage_provider=self.reopen(),
                expected=challenge,
                presenter_approved=True,
                transitioned_at=facts.NOW,
            ).state

        with ThreadPoolExecutor(max_workers=2) as pool:
            states = list(pool.map(approve, range(2)))
        self.assertEqual(states.count(app.ComputerChallengePresenterDecisionState.APPROVED), 1)
        self.assertEqual(
            sum(
                state
                in (
                    app.ComputerChallengePresenterDecisionState.CAS_LOST,
                    app.ComputerChallengePresenterDecisionState.NOT_PREPARED,
                )
                for state in states
            ),
            1,
        )

    def test_expiry_and_replacement_preserve_terminal_challenge_state(self):
        first = self.prepared(903, physical_resource_lock_id="same-resource")
        second = self.prepared(904, physical_resource_lock_id="same-resource")
        self.assertIs(
            app.read_durable_challenge(
                app_home=self.home, storage_provider=self.reopen(), challenge_id=first.challenge_id
            ).state,
            State.INVALIDATED,
        )
        decision = app.apply_presenter_decision(
            app_home=self.home,
            storage_provider=self.provider,
            expected=second,
            presenter_approved=True,
            transitioned_at=facts.ONE_MINUTE_LATER,
        )
        self.assertIs(decision.state, app.ComputerChallengePresenterDecisionState.APPROVED)
        candidate = facts._prepared_challenge(905, physical_resource_lock_id="same-resource")
        denied = app.prepare_durable_challenge(
            app_home=self.home,
            storage_provider=self.provider,
            challenge=candidate,
            now=facts.ONE_MINUTE_LATER,
        )
        self.assertIs(denied.state, Preparation.APPROVED_EXISTS)
        expired = app.access_durable_challenge(
            app_home=self.home,
            storage_provider=self.provider,
            challenge_id=second.challenge_id,
            now=second.expires_at,
        )
        self.assertIs(expired.state, State.EXPIRED)
        with (
            self.provider.session() as session,
            session.transaction() as scope,
            self.assertRaises(ComputerExecutionPersistenceError),
        ):
            session.computer_executions.compare_and_set_challenge(
                scope=scope, expected=expired, replacement=decision.receipt.challenge
            )

    def test_failed_intent_append_rolls_back_consumption_and_authority(self):
        approved = self.approved()
        selected = self.provider

        class FailingProvider:
            @contextmanager
            def session(self, **options):
                with (
                    selected.session(**options) as session,
                    patch.object(session.events, "append", side_effect=LookupError("injected")),
                ):
                    yield session

        with self.assertRaises(app.ComputerExecutionPersistenceUnavailableError):
            self.t1(approved, provider=FailingProvider())
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.computer_executions.get_challenge(approved.challenge_id), approved
            )
            self.assertIsNone(session.computer_executions.get_authority(facts._uuid(902001)))
            self.assertEqual(storage.command_events(session.events), ())
            self.assertIsNone(
                session.computer_executions.get_physical_resource_reservation(
                    approved.physical_resource_lock_id
                )
            )

    def test_commit_acknowledgement_loss_retains_intent_without_retry(self):
        approved = self.approved()
        selected = self.provider

        class LossySession:
            def __init__(self, session):
                self.session = session

            def __getattr__(self, name):
                return getattr(self.session, name)

            @contextmanager
            def transaction(self):
                with self.session.transaction() as scope:
                    yield scope
                raise TransactionCommitOutcomeUnknownError("injected lost acknowledgement")

        class LossyProvider:
            @contextmanager
            def session(self, **options):
                with selected.session(**options) as session:
                    yield LossySession(session)

        with self.assertRaises(app.ComputerExecutionPersistenceOutcomeUnknownError):
            self.t1(approved, provider=LossyProvider())
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(storage.command_events(session.events)), 1)
            self.assertIs(
                session.computer_executions.get_challenge(approved.challenge_id).state,
                State.CONSUMED,
            )
            self.assertEqual(
                session.computer_quarantine.list_quarantining_physical_resource_lock_ids(),
                (approved.physical_resource_lock_id,),
            )
            self.assertEqual(
                session.computer_executions.get_unresolved_operation_by_physical_resource_lock(
                    approved.physical_resource_lock_id
                ).operation_id,
                facts._uuid(902002),
            )

    def test_duplicate_canonical_intent_fails_inspection_and_new_admission(self):
        approved = self.approved(906, physical_resource_lock_id="reserved")
        receipt = self.t1(approved).receipt
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=receipt.intent_event.event_type,
                actor_id=receipt.intent_event.actor_id,
                source=receipt.intent_event.source,
                payload=receipt.intent_event.payload,
            )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            with self.assertRaises(ComputerExecutionPersistenceError):
                session.computer_executions.inspect_operation(receipt.operation.operation_id)
            self.assertEqual(
                session.computer_quarantine.list_quarantining_physical_resource_lock_ids(),
                (approved.physical_resource_lock_id,),
            )
        candidate = facts._prepared_challenge(907, physical_resource_lock_id="reserved")
        denied = app.prepare_durable_challenge(
            app_home=self.home,
            storage_provider=self.provider,
            challenge=candidate,
            now=facts.ONE_MINUTE_LATER,
        )
        self.assertIs(denied.state, Preparation.RESOURCE_QUARANTINED)

    def test_foreign_direct_participant_cannot_join_writer_or_snapshot(self):
        with self.provider.session() as first, self.provider.session() as second:
            challenge = facts._prepared_challenge(908)
            with first.transaction() as scope, self.assertRaises(TransactionScopeError):
                second.computer_executions.prepare_challenge(
                    scope=scope, challenge=challenge, now=facts.NOW
                )
            first.computer_executions = second.computer_executions
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("foreign participant joined read")
            with self.assertRaises(TransactionScopeError), first.transaction():
                self.fail("foreign participant joined write")

    def test_capacity_replacement_remains_within_shared_active_limit(self):
        with self.provider.session() as session, session.transaction() as scope:
            first = None
            for value in range(1000, 1256):
                challenge = facts._prepared_challenge(value)
                first = first or challenge
                self.assertIs(
                    session.computer_executions.prepare_challenge(
                        scope=scope, challenge=challenge, now=facts.NOW
                    ).state,
                    Preparation.PREPARED,
                )
            extra = facts._prepared_challenge(1256)
            self.assertIs(
                session.computer_executions.prepare_challenge(
                    scope=scope, challenge=extra, now=facts.NOW
                ).state,
                Preparation.ACTIVE_LIMIT_REACHED,
            )
            candidate = facts._prepared_challenge(
                1257,
                authority_scope=first.authority_scope,
                physical_resource_lock_id="default-1000",
            )
            self.assertIs(
                session.computer_executions.prepare_challenge(
                    scope=scope, challenge=candidate, now=facts.NOW
                ).state,
                Preparation.PREPARED,
            )
            self.assertIs(
                session.computer_executions.get_challenge(first.challenge_id).state,
                State.INVALIDATED,
            )

    def test_http_prepare_terminal_approval_execute_and_duplicate_use_supplied_store(self):
        from tests.integration.computer.surfaces import test_parity as surface

        factory = surface._production_surface_fixture
        with patch.object(
            surface,
            "_production_surface_fixture",
            side_effect=lambda: factory(storage_provider=self.provider),
        ):
            surface.ComputerExecutionSurfaceParityTests.test_http_packet_crosses_cli_approval_and_http_execution_exactly_once(
                self
            )

    def test_direct_prepare_replaces_each_sequential_family_in_same_namespace(self):
        from tests.integration.agents.runs.response_construction.preparation.test_challenge_store import (
            _ISSUED,
            _v1_challenge,
            _v2_challenge,
        )

        for value, factory in ((1300, _v1_challenge), (1301, _v2_challenge)):
            with self.subTest(family=value):
                sequential = factory()
                direct = facts._prepared_challenge(value, issued_at=_ISSUED)
                sequential = type(sequential)(
                    {
                        **sequential.payload,
                        "challenge_id": facts._uuid(value + 10),
                        "invocation_id": facts._uuid(value + 20),
                        "presenter_nonce": base64.urlsafe_b64encode(value.to_bytes(32, "big"))
                        .decode()
                        .rstrip("="),
                        "plan_commitment": "hmac-sha256:" + f"{value:064x}",
                        "fingerprint": f"{value:064x}"[:16],
                        "authority_scope": direct.authority_scope,
                        "physical_resource_lock_id": direct.physical_resource_lock_id,
                    }
                )
                with self.provider.session() as session, session.transaction() as scope:
                    self.assertEqual(
                        session.sequential_challenges.prepare(
                            scope=scope, challenge=sequential, now=_ISSUED
                        ).challenge,
                        sequential,
                    )
                result = app.prepare_durable_challenge(
                    app_home=self.home,
                    storage_provider=self.provider,
                    challenge=direct,
                    now=_ISSUED,
                )
                self.assertIs(result.state, Preparation.PREPARED)
                with self.reopen().session(readonly=True) as session, session.read_snapshot():
                    replaced = session.sequential_challenges.get(sequential.challenge_id)
                    self.assertEqual(replaced.state.value, "invalidated")
                    self.assertEqual(
                        session.sequential_challenges.active_identity_for_tuple(
                            authority_scope=direct.authority_scope,
                            physical_resource_lock_id=direct.physical_resource_lock_id,
                        ),
                        ("direct", direct.challenge_id),
                    )


class SQLiteSelectedComputerTests(SelectedComputerContract, unittest.TestCase):
    setUp = storage.SQLiteConversationStorageTests.setUp
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedComputerTests(SelectedComputerContract, unittest.TestCase):
    setUp = storage.PostgreSQLConversationStorageTests.setUp
    reopen = storage.PostgreSQLConversationStorageTests.reopen
