"""Real selected consumption/turn binding and fresh strict application readback."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.sessions.runtime import function_tool_run_binding as binder
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengeCompareAndSetError,
)
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationPersistenceError,
)
from tests.integration.agents.runs.sequential.storage import turn_binding_fixture as fixture
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native import fixture as restore_fixture
from tests.integration.substrate.restore.native import test_native_tools
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.home import initialized_home


class SelectedTurnBindingContract:
    def consume(self):
        with (
            closing(RunStorage(self.provider, self.history)) as owner,
            owner.write("fixture.initialize") as phase,
        ):
            return fixture.consume_and_bind(self, phase.session, phase.scope)

    def read(self, consumed):
        return binder.read_bound_function_tool_turn(
            consent=self.consent,
            challenge=consumed,
            storage_provider=self.reopen(),
            expected_history=self.history,
        )

    def test_competing_consumers_cannot_replay_approval_or_binding(self):
        def compete():
            try:
                return self.consume()
            except (
                SequentialRunChallengeCompareAndSetError,
                SequentialRunDelegationPersistenceError,
                binder.FunctionToolTurnBindingUnavailable,
            ):
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = tuple(workers.map(lambda _: compete(), range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(len(session.runtime.list_jobs()), 1)

    def test_failed_fresh_readback_never_replays_consumption(self):
        _, _, consumed, bound = self.consume()
        with (
            patch.object(
                MessageContentReader, "get_bounded", side_effect=OSError("unavailable")
            ) as read,
            self.assertRaises(binder.FunctionToolTurnBindingUnavailable),
        ):
            self.read(consumed)
        read.assert_called_once()
        self.assertEqual(self.read(consumed), bound)
        with self.assertRaises(SequentialRunDelegationPersistenceError):
            self.consume()
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(len(session.runtime.list_jobs()), 1)


class SQLiteSelectedTurnBindingTests(SelectedTurnBindingContract, unittest.TestCase):
    engine = "sqlite"

    def setUp(self):
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.reopen = lambda: self.enterContext(
            select_core_storage(self.home)
        ).conversation_storage()
        self.provider = self.reopen()
        fixture.arrange(self)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedTurnBindingTests(SelectedTurnBindingContract, unittest.TestCase):
    engine = "postgresql"

    reopen = native.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        fixture.arrange(self)


class _NativeTurnBindingSetup:
    def setUp(self):
        native_fixture = self.fixture_type()
        self.addCleanup(native_fixture.doCleanups)
        native_fixture.setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = native_fixture.provider()
        self.reopen = native_fixture.provider
        fixture.arrange(self)


class MySQLSelectedTurnBindingTests(
    SelectedTurnBindingContract,
    _NativeTurnBindingSetup,
    MySQLRestoreFixture,
):
    engine, fixture_type = "mysql", MySQLRestoreFixture


class OracleSelectedTurnBindingTests(
    SelectedTurnBindingContract,
    _NativeTurnBindingSetup,
    OracleRestoreFixture,
):
    engine, fixture_type = "oracle", OracleRestoreFixture


class SQLServerSelectedTurnBindingTests(
    SelectedTurnBindingContract,
    _NativeTurnBindingSetup,
    SQLServerRestoreFixture,
):
    engine, fixture_type = "sqlserver", SQLServerRestoreFixture


# Exercise populated native backup/replacement at the adapter boundary. The
# administrator's restore review/disposition workflow is a separate integration.


class PostgreSQLTurnBindingRestoreTests(restore_fixture.PostgreSQLRestoreFixture):
    prepare = test_native_tools.PostgreSQLNativeToolsTests.prepare
    export = test_native_tools.PostgreSQLNativeToolsTests.export

    def test_restored_binding_cannot_reuse_departed_history_or_gain_new_execution(self):
        from types import SimpleNamespace

        from branespace.data_layer.postgresql.database.native_tools import prepare_replacement

        archive = self.prepare()
        history, _, _, path, _ = archive
        selected = [self.provider(history, operator=True)]

        class CurrentProvider:
            def phase_session(self, **values):
                return selected[0].phase_session(**values)

            def session(self, *, readonly=False):
                return selected[0].session(readonly=readonly)

        proof = SimpleNamespace(home=path.parent, provider=CurrentProvider())
        fixture.arrange(proof)
        with proof.provider.session() as session, session.transaction() as scope:
            _, _, consumed, bound = fixture.consume_and_bind(proof, session, scope)
        current = test_native_tools.restore_export(self, archive, prepare_replacement)
        selected[0] = self.provider(current)
        for pin in (history, current):
            with (
                self.subTest(pin_is_current=pin == current),
                self.assertRaises(binder.FunctionToolTurnBindingUnavailable),
            ):
                binder.read_bound_function_tool_turn(
                    consent=proof.consent,
                    challenge=consumed,
                    storage_provider=proof.provider,
                    expected_history=pin,
                )
        with proof.provider.session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(bound.turn_id), bound)
            self.assertEqual(reader.sequential_challenges.get(consumed.challenge_id), consumed)
            self.assertEqual(len(reader.runtime.list_jobs()), 1)
