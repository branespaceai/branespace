"""Profile and paired Memory grant ownership on selected storage."""

import os
from contextlib import contextmanager
from unittest import TestCase, skipUnless
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.memory.preparation import (
    bound_preparation,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.function_tool_preparation.storage.test_authority import (
    AuthorityContract,
)
from tests.integration.agents.function_tools.storage import test_launch
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)

from . import test_memory as fixtures


class _NativeAuthorityFixture(AuthorityContract, _NativeFactsFixture):
    setUp = _NativeFactsFixture.setup_selected_fixture


class MySQLAuthorityTests(_NativeAuthorityFixture, test_launch.MySQLRestoreFixture):
    fixture_type = test_launch.MySQLRestoreFixture
    reopen = test_launch.MySQLLaunchTests.reopen


class OracleAuthorityTests(_NativeAuthorityFixture, test_launch.OracleRestoreFixture):
    fixture_type = test_launch.OracleRestoreFixture


class SQLServerAuthorityTests(_NativeAuthorityFixture, test_launch.SQLServerRestoreFixture):
    fixture_type = test_launch.SQLServerRestoreFixture


class SQLiteMemoryPairAuthorityTests(TestCase):
    fixture_type = fixtures.SQLiteMemoryTests

    def fixture(self):
        fixture = self.fixture_type()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        return fixture

    def test_unknown_pair_commit_withholds_identity_without_effect_or_retry(self):
        fixture, identities, attempts = self.fixture(), [], []
        writer = bound_preparation.runtime_authority_transaction
        grant = bound_preparation._grant_sequential_memory_profile_pair_authority

        @contextmanager
        def uncertain(**values):
            attempts.append(True)
            with writer(**values) as current:
                yield current
            raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        def retain_identity(**values):
            identities.append(values["execution_identity"])
            return grant(**values)

        with (
            patch.object(bound_preparation, "runtime_authority_transaction", uncertain),
            patch.object(
                bound_preparation,
                "_grant_sequential_memory_profile_pair_authority",
                retain_identity,
            ),
            self.assertRaises(RuntimeError),
        ):
            fixture.prepare_owner()
        self.assertEqual(attempts, [True])
        self.assertEqual(len(identities), 1)
        with self.assertRaises(RuntimeError):
            identities[0]._revalidate_currentness()
        self.assertEqual(fixture.source.requests(), [])
        self.assertFalse(fixture.memory_log.exists())


@skipUnless(os.environ.get("BRANESPACE_TEST_ORACLE_FIXTURE"), "disposable Oracle required")
class OracleMemoryPairAuthorityTests(SQLiteMemoryPairAuthorityTests):
    fixture_type = fixtures.OracleMemoryTests
