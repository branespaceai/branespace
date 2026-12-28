"""Direct execution uses one supplied transactional storage contract."""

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


class SQLiteSelectedComputerTests(SelectedComputerContract, unittest.TestCase):
    setUp = storage.SQLiteConversationStorageTests.setUp
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedComputerTests(SelectedComputerContract, unittest.TestCase):
    setUp = storage.PostgreSQLConversationStorageTests.setUp
    reopen = storage.PostgreSQLConversationStorageTests.reopen
