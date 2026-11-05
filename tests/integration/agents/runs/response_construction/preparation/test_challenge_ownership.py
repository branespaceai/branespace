"""Construction consent shares one storage owner, keeping its own exact contract."""

import os
import secrets
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.construction.initial import (
    challenge_persistence as app,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    sequential_run_response_construction_cli_approval_phrase,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge as Challenge,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode as Invalidation,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue as Decision,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState as State,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.runs.response_construction.preparation import (
    test_app_persistence as fixture,
)
from tests.integration.agents.runs.response_construction.preparation.test_challenge_store import (
    _v1_challenge,
)
from tests.integration.agents.runs.sequential.storage.test_challenge_ownership import (
    _NativeOwnershipFixture,
)
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class ConstructionChallengeOwnershipContract:
    def initialize_case(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
            self.session_type = type(session)
        self.provider = replace(self.provider, expected_history=history)
        _, _, self.prepared, self.challenge = fixture._fixture()

    def arguments(self):
        return dict(app_home=self.home, storage_provider=self.provider, expected_history=None)

    def clock(self, timestamp):
        return patch.object(
            self.session_type, "transaction_utc_timestamp", new=lambda *_: timestamp
        )

    def prepare(self, challenge=None):
        with self.clock(fixture._ISSUED):
            return app.prepare_durable_sequential_run_response_construction_challenge(
                **self.arguments(),
                challenge=challenge or self.challenge,
                now=fixture._ISSUED,
            )

    def approve(self):
        with self.clock(fixture._DECIDED):
            return (
                app.apply_cli_sequential_run_response_construction_challenge_decision_with_receipt(
                    **self.arguments(),
                    expected=self.challenge,
                    prepare_result=self.prepared,
                    approval_phrase=sequential_run_response_construction_cli_approval_phrase(
                        self.prepared.plan_commitment
                    ),
                    transitioned_at=fixture._DECIDED,
                )
            )

    def read(self, challenge=None):
        return app.read_durable_sequential_run_response_construction_challenge(
            **self.arguments(),
            challenge_id=(challenge or self.challenge).challenge_id,
        )

    def invalidate(self, challenge):
        with self.clock(fixture._DECIDED):
            return app.invalidate_durable_sequential_run_response_construction_challenge(
                **self.arguments(),
                expected=challenge,
                invalidation_code=Invalidation.RESPONSE_CONSTRUCTION_CHANGED,
                transitioned_at=fixture._DECIDED,
            )

    def candidate(self):
        commitment = secrets.token_hex(32)
        return Challenge(
            {
                **self.challenge.payload,
                "challenge_id": str(uuid4()),
                "invocation_id": str(uuid4()),
                "presenter_nonce": secrets.token_urlsafe(32),
                "plan_commitment": "hmac-sha256:" + commitment,
                "fingerprint": commitment[:16],
            }
        )

    def test_each_command_owns_one_phase_and_read_owns_one_snapshot(self):
        phase = type(self.provider).phase_session
        phases = []

        @contextmanager
        def counted(provider, **options):
            phases.append("read" if options.get("readonly") else "write")
            with phase(provider, **options) as owner:
                yield owner

        with (
            patch.object(type(self.provider), "phase_session", new=counted),
            patch.object(
                type(self.provider), "session", side_effect=AssertionError("helper acquisition")
            ),
        ):
            self.assertEqual(self.prepare().challenge, self.challenge)
            approved = self.approve()
            self.assertTrue(approved.applied)
            self.assertIs(self.invalidate(approved.challenge).state, State.INVALIDATED)
            candidate = self.candidate()
            self.assertEqual(self.prepare(candidate).challenge, candidate)
            with self.clock(fixture._EXPIRES):
                expired = app.access_durable_sequential_run_response_construction_challenge(
                    **self.arguments(),
                    challenge_id=candidate.challenge_id,
                    now=fixture._ISSUED,
                )
            self.assertIs(expired.state, State.EXPIRED)
            self.assertEqual(self.read(candidate), expired)
        self.assertEqual(phases, ["write"] * 5 + ["read"])

    def test_prepared_replacement_keeps_the_construction_disposition(self):
        self.prepare()
        candidate = self.candidate()
        self.assertEqual(self.prepare(candidate).challenge, candidate)
        previous = self.read()
        self.assertIs(previous.invalidation_code, Invalidation.REPLACED)
        self.assertEqual(
            previous.payload["response_construction"],
            self.challenge.payload["response_construction"],
        )
        self.assertEqual(self.read(candidate), candidate)

    def test_acknowledged_winner_survives_a_later_transition(self):
        self.prepare()
        phase = type(self.provider).phase_session
        advanced = []

        @contextmanager
        def advance(provider, **options):
            with phase(provider, **options) as owner:
                yield owner
            if not advanced:
                advanced.append(True)
                advanced.append(self.invalidate(self.read()))

        with patch.object(type(self.provider), "phase_session", new=advance):
            receipt = self.approve()
        self.assertTrue(receipt.applied)
        self.assertIs(receipt.challenge.state, State.APPROVED)
        self.assertEqual(self.read(), advanced[1])
        self.assertIs(self.read().state, State.INVALIDATED)
        self.assertFalse(self.approve().applied)

    def test_lost_commit_acknowledgement_withholds_custody_without_replay(self):
        self.prepare()
        phase = type(self.provider).phase_session

        @contextmanager
        def lose_commit(provider, **options):
            with phase(provider, **options) as owner:
                transaction = type(owner).admitted_transaction

                @contextmanager
                def unacknowledged(owner, **options):
                    with transaction(owner, **options) as result:
                        yield result
                    raise TransactionCommitOutcomeUnknownError("synthetic acknowledgement")

                with patch.object(type(owner), "admitted_transaction", new=unacknowledged):
                    yield owner

        with (
            patch.object(type(self.provider), "phase_session", new=lose_commit),
            self.assertRaises(
                app.SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError
            ),
        ):
            self.approve()
        self.assertIs(self.read().state, State.APPROVED)
        self.assertFalse(self.approve().applied)

    def test_cleanup_failure_withholds_receipt_without_replay(self):
        self.prepare()
        phase = type(self.provider).phase_session

        @contextmanager
        def lose_cleanup(provider, **options):
            with phase(provider, **options) as owner:
                yield owner
            raise OSError("synthetic cleanup acknowledgement")

        with (
            patch.object(type(self.provider), "phase_session", new=lose_cleanup),
            self.assertRaises(
                app.SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError
            ),
        ):
            self.approve()
        self.assertIs(self.read().state, State.APPROVED)
        self.assertFalse(self.approve().applied)

    def assert_validator_write_rejected(self, function, *, after_cas):
        self.prepare()
        phase = type(self.provider).phase_session
        original = getattr(app, function)
        sessions, mutations = [], []

        @contextmanager
        def capture(provider, **options):
            with phase(provider, **options) as owner:
                sessions.append(owner._session)
                yield owner

        def mutate(*args, **kwargs):
            result = original(*args, **kwargs)
            if sessions and (not after_cas or result.state is State.APPROVED):
                session = sessions[-1]
                session.events.append_in_current_transaction(
                    scope=session.transactions._storage_phase.scope,
                    event_type="test.challenge.validator",
                    source="test.challenge",
                    actor_id=None,
                    payload={},
                )
                mutations.append(True)
            return result

        with (
            patch.object(type(self.provider), "phase_session", new=capture),
            patch.object(app, function, new=mutate),
            self.assertRaises(
                app.SequentialRunResponseConstructionChallengePersistenceUnavailableError
            ),
        ):
            self.approve()
        self.assertEqual(mutations, [True])
        self.assertEqual(self.read(), self.challenge)
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertEqual(
                session.events.list_events_by_type(event_types=("test.challenge.validator",)), ()
            )

    def test_decision_validator_cannot_acknowledge_its_own_write(self):
        self.assert_validator_write_rejected(
            "decide_sequential_run_response_construction_challenge_cli",
            after_cas=False,
        )

    def test_receipt_validator_write_rolls_back_the_decision(self):
        self.assert_validator_write_rejected("_v2_challenge", after_cas=True)

    def test_wrong_profile_expiry_rolls_back_before_receipt_release(self):
        challenge = _v1_challenge()
        with (
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            session.sequential_challenges.prepare(
                scope=scope, challenge=challenge, now=fixture._ISSUED
            )
        with (
            self.clock(challenge.payload["expires_at"]),
            self.assertRaises(
                app.SequentialRunResponseConstructionChallengePersistenceUnavailableError
            ),
        ):
            app.access_durable_sequential_run_response_construction_challenge(
                **self.arguments(),
                challenge_id=challenge.challenge_id,
                now=fixture._ISSUED,
            )
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertEqual(session.sequential_challenges.get(challenge.challenge_id), challenge)

    def test_verified_web_decision_keeps_one_exact_winner(self):
        _, _, self.prepared, self.challenge = fixture._fixture(
            command_origin="local.http",
            presenter_id=SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
            approval_method=SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
            presenter_session_id=str(uuid4()),
        )
        self.prepare()
        with self.clock(fixture._DECIDED):
            arguments = dict(
                **self.arguments(),
                expected=self.challenge,
                prepare_result=self.prepared,
                transitioned_at=fixture._DECIDED,
            )
            winner = app.apply_verified_web_sequential_run_response_construction_challenge_decision_with_receipt(
                **arguments,
                decision=Decision.APPROVE,
            )
            loser = app.apply_verified_web_sequential_run_response_construction_challenge_decision_with_receipt(
                **arguments,
                decision=Decision.DENY,
            )
        self.assertTrue(winner.applied)
        self.assertFalse(loser.applied)
        self.assertEqual(winner.challenge, loser.challenge)
        self.assertIs(self.read().state, State.APPROVED)


class SQLiteConstructionChallengeOwnershipTests(
    ConstructionChallengeOwnershipContract, unittest.TestCase
):
    reopen = native.SQLiteConversationStorageTests.reopen

    def setUp(self):
        native.SQLiteConversationStorageTests.setUp(self)
        self.initialize_case()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLConstructionChallengeOwnershipTests(
    ConstructionChallengeOwnershipContract, unittest.TestCase
):
    reopen = native.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.initialize_case()


class MySQLConstructionChallengeOwnershipTests(
    ConstructionChallengeOwnershipContract,
    _NativeOwnershipFixture,
    MySQLRestoreFixture,
):
    fixture_type = MySQLRestoreFixture


class OracleConstructionChallengeOwnershipTests(
    ConstructionChallengeOwnershipContract,
    _NativeOwnershipFixture,
    OracleRestoreFixture,
):
    fixture_type = OracleRestoreFixture


class SQLServerConstructionChallengeOwnershipTests(
    ConstructionChallengeOwnershipContract,
    _NativeOwnershipFixture,
    SQLServerRestoreFixture,
):
    fixture_type = SQLServerRestoreFixture
