"""One selected owner per initial-consent operation on every admitted engine."""

import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.preparation.initial import persistence as app
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeInvalidationCode as Invalidation,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState as State,
)
from tests.integration.agents.runs.sequential.admission import test_initial_challenge as fixture
from tests.integration.agents.runs.sequential.storage.test_challenges import (
    SelectedChallengeContract,
)
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class _NativeChallengeContractAliases:
    test_commit_loss = SelectedChallengeContract.test_lost_commit_acknowledgement_is_unknown_without_retrying_approval
    test_postcommit_session_cleanup_failure_is_unknown = (
        SelectedChallengeContract.test_postcommit_session_cleanup_failure_is_unknown
    )
    test_prepared_replacement_is_atomic_and_retains_prior_disposition = (
        SelectedChallengeContract.test_prepared_replacement_is_atomic_and_retains_prior_disposition
    )
    test_expiry_uses_clock_after_writer_admission = (
        SelectedChallengeContract.test_expiry_uses_clock_after_writer_admission
    )
    test_verified_web_decision_requires_exact_packet_and_has_one_cas = (
        SelectedChallengeContract.test_verified_web_decision_requires_exact_packet_and_has_one_cas
    )


class ChallengeOwnershipContract:
    initialize_case = SelectedChallengeContract.initialize_case
    prepare = SelectedChallengeContract.prepare
    approve = SelectedChallengeContract.approve
    read = SelectedChallengeContract.read
    candidate = SelectedChallengeContract.candidate

    def invalidate(self, challenge):
        return app.invalidate_durable_sequential_run_challenge(
            app_home=self.app_home,
            storage_provider=self.provider,
            expected=challenge,
            invalidation_code=Invalidation.GENERATION_CHANGED,
            transitioned_at=fixture._AFTER_APPROVAL,
        )

    def test_each_command_owns_one_phase_and_inspection_owns_one_snapshot(self):
        phase = type(self.provider).phase_session
        phases = []

        @contextmanager
        def count_phase(provider, **options):
            phases.append("read" if options.get("readonly", False) else "write")
            with phase(provider, **options) as owner:
                yield owner

        with (
            patch.object(type(self.provider), "phase_session", new=count_phase),
            patch.object(
                type(self.provider), "session", side_effect=AssertionError("helper session")
            ),
        ):
            self.assertEqual(self.prepare().challenge, self.challenge)
            approved = self.approve()
            self.assertTrue(approved.applied)
            self.assertIs(self.invalidate(approved.challenge).state, State.INVALIDATED)
            candidate = self.candidate()
            self.assertEqual(self.prepare(candidate).challenge, candidate)
            with patch.object(app, "_transaction_utc_timestamp", return_value=fixture._EXPIRES):
                expired = app.access_durable_sequential_run_challenge(
                    app_home=self.app_home,
                    storage_provider=self.provider,
                    challenge_id=candidate.challenge_id,
                    now=fixture._ISSUED,
                )
            self.assertIs(expired.state, State.EXPIRED)
            observed = app.read_durable_sequential_run_challenge(
                app_home=self.app_home,
                storage_provider=self.provider,
                challenge_id=candidate.challenge_id,
            )
            self.assertEqual(observed, expired)
        self.assertEqual(phases, ["write"] * 5 + ["read"])

    def test_acknowledged_winner_survives_a_later_challenge_transition(self):
        self.prepare()
        phase = type(self.provider).phase_session
        advanced = []

        @contextmanager
        def advance_after_commit(provider, **options):
            with phase(provider, **options) as owner:
                yield owner
            if not advanced:
                advanced.append(True)
                current = self.read()
                self.assertIs(current.state, State.APPROVED)
                advanced.append(self.invalidate(current))

        with patch.object(type(self.provider), "phase_session", new=advance_after_commit):
            receipt = self.approve()
        self.assertTrue(receipt.applied)
        self.assertIs(receipt.challenge.state, State.APPROVED)
        self.assertEqual(self.read(), advanced[1])
        self.assertIs(self.read().state, State.INVALIDATED)
        self.assertFalse(self.approve().applied)

    def test_scoped_authority_callback_write_rolls_back_before_implicit_approval(self):
        self.prepare()
        checked = []

        def mutating_authority(session, scope):
            checked.append(True)
            session.events.append_in_current_transaction(
                scope=scope,
                event_type="test.challenge.guard",
                source="test.challenge",
                actor_id=None,
                payload={},
            )

        with self.assertRaises(app.SequentialRunInitialChallengePersistenceUnavailableError):
            app.apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt(
                app_home=self.app_home,
                storage_provider=self.provider,
                expected=self.challenge,
                prepare_result=self.prepare_result,
                storage_authority_revalidator=mutating_authority,
            )
        self.assertEqual(checked, [True])
        self.assertEqual(self.read(), self.challenge)
        self.assert_no_guard_event()

    def test_pure_decision_cannot_acknowledge_its_own_scoped_write(self):
        self.prepare()
        phase = type(self.provider).phase_session
        decide = app.decide_sequential_run_challenge_cli
        sessions = []

        @contextmanager
        def capture(provider, **options):
            with phase(provider, **options) as owner:
                sessions.append(owner._session)
                yield owner

        def mutating_decision(*arguments, **options):
            result = decide(*arguments, **options)
            session = sessions[-1]
            session.events.append_in_current_transaction(
                scope=session.transactions._storage_phase.scope,
                event_type="test.challenge.guard",
                source="test.challenge",
                actor_id=None,
                payload={},
            )
            return result

        with (
            patch.object(type(self.provider), "phase_session", new=capture),
            patch.object(app, "decide_sequential_run_challenge_cli", new=mutating_decision),
            self.assertRaises(app.SequentialRunInitialChallengePersistenceUnavailableError),
        ):
            self.approve()
        self.assertEqual(self.read(), self.challenge)
        self.assert_no_guard_event()

    def assert_no_guard_event(self):
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertEqual(
                session.events.list_events_by_type(
                    event_types=("test.challenge.guard",),
                ),
                (),
            )


class SQLiteChallengeOwnershipTests(ChallengeOwnershipContract, unittest.TestCase):
    reopen = native.SQLiteConversationStorageTests.reopen

    def setUp(self):
        native.SQLiteConversationStorageTests.setUp(self)
        self.initialize_case()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL not supplied",
)
class PostgreSQLChallengeOwnershipTests(ChallengeOwnershipContract, unittest.TestCase):
    reopen = native.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.initialize_case()


class _NativeOwnershipFixture:
    def setUp(self):
        fixture = self.fixture_type()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.provider = fixture.provider()
        self.initialize_case()

    def reopen(self):
        return self.provider


class MySQLChallengeOwnershipTests(
    ChallengeOwnershipContract,
    _NativeChallengeContractAliases,
    _NativeOwnershipFixture,
    MySQLRestoreFixture,
):
    fixture_type = MySQLRestoreFixture


class OracleChallengeOwnershipTests(
    ChallengeOwnershipContract,
    _NativeChallengeContractAliases,
    _NativeOwnershipFixture,
    OracleRestoreFixture,
):
    fixture_type = OracleRestoreFixture


class SQLServerChallengeOwnershipTests(
    ChallengeOwnershipContract,
    _NativeChallengeContractAliases,
    _NativeOwnershipFixture,
    SQLServerRestoreFixture,
):
    fixture_type = SQLServerRestoreFixture
