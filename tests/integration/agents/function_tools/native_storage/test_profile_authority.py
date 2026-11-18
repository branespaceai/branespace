"""Profile and paired Memory grant ownership on selected storage."""

import os
from contextlib import contextmanager
from unittest import TestCase, skipUnless
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.memory.preparation import (
    authority,
    bound_preparation,
)
from branespace.data_layer.transactions.connections import StorageVisitCounter
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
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

    def test_pair_uses_one_fresh_writer_and_releases_only_after_commit(self):
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore
        from tests.support.agents.performance.timer import StageTimer

        fixture, visits, history_reads = self.fixture(), [], []
        writer = bound_preparation.runtime_authority_transaction

        @contextmanager
        def measured(**values):
            counter = StorageVisitCounter()
            timer = StageTimer()
            timer.watch(SQLiteHistoryStore._heads, kind="count", label="history_heads")
            with counter.capture(), timer, writer(**values) as result:
                self.assertEqual(
                    result[0].admitted_history,
                    values["runtime_loading_result"]._publication_metadata.history,
                )
                yield result
            visits.append(counter.snapshot()["visits"])
            history_reads.append(sum(row["calls"] for row in timer.snapshot()["calls"]
                                     if row["boundary"] == "history_heads"))

        with patch.object(bound_preparation, "runtime_authority_transaction", measured):
            fixture.prepare_owner()
        self.assertEqual(visits, [1])
        if self.fixture_type is fixtures.SQLiteMemoryTests:
            # This generic writer retains its one native current-history read.
            # The SQLite probe makes no assertion about another engine's calls.
            self.assertEqual(history_reads, [1])
        self.assertEqual(fixture.source.requests(), [])
        self.assertFalse(fixture.memory_log.exists())

    def test_second_grant_failure_rolls_back_first_without_dispatch_or_retry(self):
        fixture, calls, capabilities = self.fixture(), [], []
        grant = authority._grant_prepared_memory_operation_authority

        def fail_second(**values):
            calls.append(values["_transaction_scope"])
            capabilities.append(values["prepared"].binding.capability_name)
            if len(calls) == 2:
                raise RuntimeError("synthetic second grant refusal")
            return grant(**values)

        before = fixture.events()
        with (patch.object(authority, "_grant_prepared_memory_operation_authority", fail_second),
              self.assertRaises(RuntimeError)):
            fixture.prepare_owner()
        self.assertEqual(len(calls), 2)
        self.assertIs(calls[0], calls[1])
        grants = [event for event in fixture.events()[len(before):]
                  if event.event_type == SCOPED_PERMISSION_GRANTED_EVENT_TYPE
                  and event.payload.get("capability_name") in capabilities]
        self.assertEqual(grants, [])
        self.assertEqual(fixture.source.requests(), [])
        self.assertFalse(fixture.memory_log.exists())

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
            patch.object(bound_preparation, "_grant_sequential_memory_profile_pair_authority",
                         retain_identity),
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
