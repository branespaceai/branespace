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
