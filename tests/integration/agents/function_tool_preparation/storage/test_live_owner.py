"""Selected live initial owner from public intake to one-use launch custody."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation import owner as owners
from branespace.app.services.agents.runs.sequential.preparation.initial import persistence
from branespace.app.services.agents.runs.sequential.preparation.session import initialization
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_cli_turn,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
    sequential_run_cli_approval_phrase,
)
from tests.integration.agents.function_tool_preparation.storage import (
    fixture,
    test_intake,
    test_profile,
)
from tests.integration.agents.runs.sequential.admission.test_http_preparation import _proof

_PRESENTER = (
    "branespace.app.services.agents.runs.function_tools.preparation.owner."
    "LocalSequentialRunInitialChallengePresenter.present"
)


class LiveOwnerContract(fixture.ProfileFixture):
    authority = test_intake.IntakeContract.authority
    command = test_intake.IntakeContract.command
    arrange_intake = test_intake.IntakeContract.arrange_intake
    prepare_context = test_intake.IntakeContract.prepare_context
    web_roles = test_intake.IntakeContract.web_roles
    submit_web = test_intake.IntakeContract.submit_web
    prepare_web_context = test_intake.IntakeContract.prepare_web_context

    def prepare_owner(self):
        self.arrange_intake()
        _, self.turn = submit_function_tool_cli_turn(**self.intake)
        self.prepared = self.prepare_context()
        owner = owners.prepare_function_tool_cli_initial_run(self.prepared)
        self.addCleanup(owner.close)
        return owner

    def read(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.sequential_challenges.get(
                self.prepared.prepare_result.challenge_packet.challenge_id
            )

    def no_run(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.list_jobs(), ())
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_real_cli_owner_transfers_selected_zero_move_launch_once(self):
        owner = self.prepare_owner()
        with patch(_PRESENTER, return_value=True) as presenter:
            result = owner.present_and_consume()
        presenter.assert_called_once_with(self.prepared.prepare_result)
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        prepared, _, claim, _ = result.custody._claim_for_worker_launch()
        self.assertIs(prepared, self.prepared)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.sequential_challenges.get(result.challenge.challenge_id), result.challenge
            )
            self.assertEqual(len(session.runtime.list_jobs()), 1)
            self.assertEqual(session.turns.get(self.turn.turn_id).run_id, claim.run.id)
            self.assertIsNone(
                session.sequential_challenges.active_identity_for_tuple(
                    authority_scope=result.challenge.payload["authority_scope"],
                    physical_resource_lock_id=result.challenge.payload["physical_resource_lock_id"],
                )
            )
        with self.assertRaises(RuntimeError):
            result.custody._claim_for_worker_launch()
        with self.assertRaises(owners.FunctionToolInitialOwnerUnavailable):
            owner.present_and_consume()
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_wrong_thread_cannot_decide_and_cli_denial_creates_no_run(self):
        owner = self.prepare_owner()
        initial = self.read()
        with (
            ThreadPoolExecutor(max_workers=1) as threads,
            self.assertRaises(owners.FunctionToolInitialOwnerUnavailable),
        ):
            threads.submit(owner.present_and_consume).result()
        self.assertEqual(self.read(), initial)
        with patch(_PRESENTER, return_value=False):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "denied")
        self.assertEqual(self.read().state.value, "invalidated")
        self.assertIsNone(result.custody)
        self.no_run()

    def test_launch_handoff_uses_the_confirmed_consumed_challenge(self):
        owner = self.prepare_owner()
        initialize = owners._consume_approved_challenge_and_initialize_sequential_agent_session
        confirmed = []

        def capture(**values):
            result = initialize(**values)
            confirmed.append(result)
            return result

        with (
            patch(_PRESENTER, return_value=True),
            patch.object(
                owners,
                "_consume_approved_challenge_and_initialize_sequential_agent_session",
                capture,
            ),
        ):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        self.assertEqual(len(confirmed), 1)
        self.assertIs(result.challenge, confirmed[0].consumed_challenge)
        self.assertEqual(result.challenge.state.value, "consumed")
        self.assertEqual(self.read(), result.challenge)
        self.assertEqual(self.source.requests(), [])

    def test_launch_handoff_uses_only_its_confirmed_turn_receipt(self):
        from branespace.app.services.agents.sessions.runtime import function_tool_run_binding

        owner = self.prepare_owner()
        initialize = owners._consume_approved_challenge_and_initialize_sequential_agent_session
        confirmed = []

        def capture(**values):
            result = initialize(**values)
            confirmed.append((result.custody, result.custody._function_tool_readback[2]))
            return result

        readback = function_tool_run_binding.read_bound_function_tool_turn_in_session
        with (
            patch(_PRESENTER, return_value=True),
            patch.object(
                owners,
                "_consume_approved_challenge_and_initialize_sequential_agent_session",
                capture,
            ),
            patch.object(
                function_tool_run_binding,
                "read_bound_function_tool_turn_in_session",
                wraps=readback,
            ) as read,
        ):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        read.assert_called_once()
        self.assertEqual(len(confirmed), 1)
        session, turn = confirmed[0]
        self.assertIs(result.custody._turn, turn)
        self.assertEqual(turn.turn_id, self.turn.turn_id)
        self.assertIsNone(session._function_tool_readback)
        with self.assertRaises(RuntimeError):
            session._take_confirmed_function_tool_turn(
                consent=self.prepared, challenge=result.challenge
            )
        self.assertEqual(self.source.requests(), [])

    def _refuse_inexact_launch_turn_receipt(self, *, missing):
        owner = self.prepare_owner()
        initialize = owners._consume_approved_challenge_and_initialize_sequential_agent_session

        def replace_receipt(**values):
            result = initialize(**values)
            session = result.custody
            consent, challenge, turn = session._function_tool_readback
            session._function_tool_readback = (
                None if missing else (consent, challenge, replace(turn, run_id=str(uuid4())))
            )
            return result

        with (
            patch(_PRESENTER, return_value=True),
            patch.object(
                owners,
                "_consume_approved_challenge_and_initialize_sequential_agent_session",
                replace_receipt,
            ),
        ):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.custody)
        self.assertEqual(self.read().state.value, "consumed")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.runtime.list_jobs()), 1)
            self.assertIsNotNone(session.turns.get(self.turn.turn_id).run_id)
        self.assertEqual(self.source.requests(), [])

    def test_missing_confirmed_turn_receipt_cannot_mint_launch_custody(self):
        self._refuse_inexact_launch_turn_receipt(missing=True)

    def test_foreign_confirmed_turn_receipt_cannot_mint_launch_custody(self):
        self._refuse_inexact_launch_turn_receipt(missing=False)

    def test_failed_confirmation_cleanup_never_issues_turn_receipt(self):
        from contextlib import contextmanager

        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        owner = self.prepare_owner()
        read = RunStorage.read
        confirmations = []

        @contextmanager
        def unconfirmed(storage, operation):
            with read(storage, operation) as phase:
                yield phase
            if operation == "sequential.initialize_confirmation":
                confirmations.append(True)
                raise TransactionScopeError("Injected confirmation cleanup loss.")

        with (
            patch(_PRESENTER, return_value=True),
            patch.object(RunStorage, "read", unconfirmed),
            patch.object(initialization, "InitializedSequentialAgentSessionCustody") as custody,
        ):
            result = owner.present_and_consume()
        self.assertEqual(confirmations, [True])
        custody.assert_not_called()
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.custody)
        self.assertEqual(self.read().state.value, "consumed")
        self.assertEqual(self.source.requests(), [])

    def test_approval_lost_acknowledgement_never_consumes_or_reprompts(self):
        owner = self.prepare_owner()
        apply = owners.apply_cli_sequential_run_challenge_decision_with_receipt

        def lose_acknowledgement(**arguments):
            apply(**arguments)
            raise persistence.SequentialRunInitialChallengePersistenceOutcomeUnknownError

        with (
            patch(_PRESENTER, return_value=True),
            patch.object(
                owners,
                "apply_cli_sequential_run_challenge_decision_with_receipt",
                lose_acknowledgement,
            ),
        ):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.custody)
        self.assertEqual(self.read().state.value, "approved")
        with self.assertRaises(owners.FunctionToolInitialOwnerUnavailable):
            owner.present_and_consume()
        self.no_run()

    def test_lost_post_consumption_readback_preserves_one_run_without_launch(self):
        owner = self.prepare_owner()
        with (
            patch(_PRESENTER, return_value=True),
            patch.object(
                initialization,
                "_strict_sequential_run_challenge_readback",
                side_effect=persistence.SequentialRunInitialChallengePersistenceUnavailableError,
            ),
        ):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.custody)
        self.assertEqual(self.read().state.value, "consumed")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.runtime.list_jobs()), 1)
            self.assertIsNotNone(session.turns.get(self.turn.turn_id).run_id)
        with self.assertRaises(owners.FunctionToolInitialOwnerUnavailable):
            owner.present_and_consume()
        duplicate, claimed = submit_function_tool_cli_turn(**self.intake)
        self.assertTrue(duplicate.duplicate)
        self.assertIsNone(claimed)
        self.assertEqual(self.source.requests(), [])

    def test_foreign_history_is_rejected_inside_approval_writer_before_cas(self):
        owner = self.prepare_owner()
        initial = self.read()
        history = owner._storage["expected_history"]
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        with self.reopen().session(readonly=True) as session:
            challenge_type = type(session.sequential_challenges)
        with (
            patch.object(challenge_type, "compare_and_set") as cas,
            self.assertRaises(persistence.SequentialRunInitialChallengePersistenceUnavailableError),
        ):
            persistence.apply_cli_sequential_run_challenge_decision_with_receipt(
                app_home=self.home,
                storage_provider=self.reopen(),
                expected_history=foreign,
                expected=initial,
                prepare_result=self.prepared.prepare_result,
                approval_phrase=sequential_run_cli_approval_phrase(
                    self.prepared.prepare_result.plan_commitment
                ),
                transitioned_at=self.prepared.prepare_result.plan.payload["issued_at"],
            )
        cas.assert_not_called()
        self.assertEqual(self.read(), initial)
        self.no_run()

    def prepare_web_owner(self, *, per_operation=False):
        self.arrange_intake()
        self.roles, self.registry = self.web_roles()
        grants = FunctionToolProfileAuthority(
            profile=self.roles.profile, computer=self.roles.computer
        )
        self.web_grants = grants
        self.addCleanup(grants.close)
        grants.authorize_all(**(self.command(grants.inspect()) | {"command_origin": "local.http"}))
        _, self.turn = self.submit_web(self.roles)
        self.prepared = self.prepare_web_context(self.roles, self.turn, per_operation=per_operation)
        owner = owners.prepare_function_tool_web_initial_run(self.prepared)
        self.addCleanup(owner.close)
        return owner

    def web_input(self, decision=SequentialRunApprovalDecisionValue.APPROVE):
        return dict(
            challenge_packet=self.prepared.prepare_result.challenge_packet,
            decision=decision,
            presenter_proof=_proof(
                challenge=self.read(), session=self.web_session, decision=decision
            ),
        )

    def test_signed_web_owner_transfers_one_native_custody_without_cli_prompt(self):
        owner = self.prepare_web_owner()
        arguments = self.web_input()
        initial = self.read()
        with patch(_PRESENTER, side_effect=AssertionError("CLI prompt")):
            with self.assertRaises(owners.FunctionToolInitialWebDecisionRejected):
                owner.decide_web_and_consume(
                    **(
                        arguments
                        | {
                            "presenter_proof": replace(
                                arguments["presenter_proof"], mac="hmac-sha256:" + "0" * 64
                            )
                        }
                    )
                )
            self.assertEqual(self.read(), initial)
            result = owner.decide_web_and_consume(**arguments)
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        _, _, claim, _ = result.custody._claim_for_worker_launch()
        self.assertEqual(claim.job.payload["initiator"]["command_origin"], "local.http")
        self.assertEqual(self.read(), result.challenge)
        with self.assertRaises(owners.FunctionToolInitialOwnerUnavailable):
            owner.decide_web_and_consume(**arguments)
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(len(session.runtime.list_jobs()), 1)
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_signed_web_denial_creates_no_launch(self):
        owner = self.prepare_web_owner()
        result = owner.decide_web_and_consume(
            **self.web_input(SequentialRunApprovalDecisionValue.DENY)
        )
        self.assertEqual(result.state.value, "denied")
        self.assertIsNone(result.custody)
        self.assertEqual(self.read().state.value, "invalidated")
        self.no_run()

    def test_lost_web_presenter_prevents_decision_and_launch(self):
        owner = self.prepare_web_owner()
        arguments = self.web_input()
        initial = self.read()
        self.registry.close()
        result = owner.decide_web_and_consume(**arguments)
        self.assertEqual(result.state.value, "unavailable")
        self.assertIsNone(result.custody)
        self.assertEqual(self.read(), initial)
        self.no_run()


class SQLiteLiveOwnerTests(LiveOwnerContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLLiveOwnerTests(LiveOwnerContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_native_cli_owner_and_launch_never_open_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            self.test_real_cli_owner_transfers_selected_zero_move_launch_once()
            opened.assert_not_called()

    def test_native_web_owner_and_launch_never_open_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            self.test_signed_web_owner_transfers_one_native_custody_without_cli_prompt()
            opened.assert_not_called()
