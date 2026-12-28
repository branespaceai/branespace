"""Invocation-local parent and catalog observation custody and invalidation."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
    invocation_parent_rows,
)
from branespace.app.services.agents.tools.authority.binding_observation import (
    _BindingObservationTransfer,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.currentness import FunctionToolInvocationCurrentnessRequest
from tests.integration.agents.function_tools.authority_contracts.invocation_readback import (
    InvocationReadbackContract,
)
from tests.integration.agents.function_tools.storage import test_currentness as currentness_fixture
from tests.integration.agents.function_tools.storage import test_journal as journal_fixture


class SQLiteInvocationReadbackTests(InvocationReadbackContract, unittest.TestCase):
    setUp = journal_fixture.SQLiteJournalTests.setUp
    reopen = journal_fixture.SQLiteJournalTests.reopen
    parameter = "?"


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLInvocationReadbackTests(InvocationReadbackContract, unittest.TestCase):
    setUp = journal_fixture.PostgreSQLJournalTests.setUp
    reopen = journal_fixture.PostgreSQLJournalTests.reopen
    parameter = "%s"


class BindingObservationTests(journal_fixture.SelectedJournalFixture, unittest.TestCase):
    setUp = journal_fixture.SQLiteJournalTests.setUp
    reopen = journal_fixture.SQLiteJournalTests.reopen

    def make_transfer(self, phase):
        binding = object()
        profile = SimpleNamespace(_require_configuration_identity=lambda: None)
        live = SimpleNamespace(
            _storage=self.run_storage, _binding=binding, _profile=profile, _check=lambda: None
        )
        owner = SimpleNamespace(
            _storage=self.run_storage,
            _history=self.history,
            _binding=binding,
            _closed=False,
            _checking=True,
            _owner_thread=get_ident(),
        )
        runtime = SimpleNamespace(_publication_metadata=object())
        catalog = SimpleNamespace(
            _closed=Event(),
            _authority=SimpleNamespace(
                _closed=False, _home=self.home, _roots=(), _options=object()
            ),
            _provider=self.provider,
            _mounted=SimpleNamespace(loading_result_for_host=lambda **_: runtime),
        )
        tool = SimpleNamespace(
            binding=object(),
            _catalog=catalog,
            _route=SimpleNamespace(_runtime_snapshot=runtime),
            _readiness_revision=1,
            _require_route_current=lambda: None,
        )
        return _BindingObservationTransfer(
            owner, live, profile, (tool,), phase, phase.scope, ("tool",)
        )


class InvocationParentObservationTests(
    currentness_fixture.SelectedWorkerFixture, unittest.TestCase
):
    setUp = currentness_fixture.SQLiteWorkerCurrentnessTests.setUp
    reopen = currentness_fixture.SQLiteWorkerCurrentnessTests.reopen

    def request(self):
        turn = self.outer._turn
        return FunctionToolInvocationCurrentnessRequest(
            self.history,
            self.claim.job.id,
            self.claim.run.id,
            self.claim.delegation.delegation_id,
            turn.turn_id,
            turn.conversation_id,
            turn.accepted_event_sequence,
            turn.execution_profile,
        )

    def test_same_phase_foreign_scope_thread_reentry_and_malformed_facts_deny(self):
        self.arrange()
        request = self.request()
        with self.storage.write("fixture_guard") as phase:
            session = phase.session
            read = session.read_function_tool_invocation_currentness
            with self.assertRaises(TransactionScopeError):
                read(request, scope=object())
            with invocation_parent_rows(self.outer, phase) as rows:
                with (
                    ThreadPoolExecutor(max_workers=1) as executor,
                    self.assertRaises(TransactionScopeError),
                ):
                    executor.submit(rows.read).result(2)
                with (
                    patch.object(
                        type(session),
                        "read_function_tool_invocation_currentness",
                        side_effect=lambda *a, **kw: rows.read(),
                    ),
                    self.assertRaises(TransactionScopeError),
                ):
                    rows.read()
                facts = read(request, scope=phase.scope)
                for bad in (
                    replace(facts, private_turn=None),
                    replace(facts, conversation_ownership=None),
                    replace(facts, request=replace(request, execution_profile="different")),
                ):
                    with self.assertRaises(ValueError):
                        rows.require_facts(bad)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLBindingObservationTests(journal_fixture.SelectedJournalFixture, unittest.TestCase):
    def setUp(self):
        import tempfile

        from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

        if getattr(PostgreSQLRestoreFixture, "__unittest_skip__", False):
            self.skipTest(PostgreSQLRestoreFixture.__unittest_skip_why__)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.binding_native = PostgreSQLRestoreFixture()
        self.addCleanup(self.binding_native.doCleanups)
        self.binding_native.setUp()
        self.destination = self.binding_native.runtime
        self.store_id = self.binding_native.identity.store_id
        self.provider = self.reopen()

    reopen = journal_fixture.PostgreSQLJournalTests.reopen

    make_transfer = BindingObservationTests.make_transfer

    def selected_arrange(self):
        from dataclasses import replace

        from branespace.data_layer.postgresql.database.connection import PostgreSQLConnectionOwner
        from branespace.data_layer.postgresql.runtime.provider_selection import (
            require_selected_revision,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageRevision

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
            revision = CoreStorageRevision(
                history.identity, 1, "a" * 64, history.identity.bootstrap_digest
            )
            require_selected_revision(session._connection, revision)
        owner = PostgreSQLConnectionOwner(
            self.destination, expected_revision=revision, expected_history=history
        )
        self.addCleanup(owner.close)
        self.provider = replace(
            self.provider,
            expected_revision=revision,
            expected_history=history,
            connection_owner=owner,
        )
        self.arrange_runtime()

    def test_committed_projection_change_retires_transfer_and_fresh_check_succeeds(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        self.selected_arrange()
        with self.run_storage.write("fixture.transfer") as phase:
            transfer = self.make_transfer(phase)
            original = phase.session.runtime.get_job(self.parents["job_id"])
            transfer.acquired["original"] = original
            before_head = phase.session.events.head_sequence()
            with open_connection(self.destination) as independent:
                cursor = independent.execute(
                    "UPDATE jobs SET updated_at=%s WHERE id=%s",
                    ("2026-10-31T09:01:02.000Z", self.parents["job_id"]),
                )
                self.assertEqual(cursor.rowcount, 1)
            self.assertEqual(phase.session.events.head_sequence(), before_head)
            fresh = transfer.for_leaf()
            self.assertTrue(transfer.retired)
            self.assertIs(fresh, transfer.fresh)
            self.assertEqual(fresh, {})
            current = phase.session.runtime.get_job(self.parents["job_id"])
            self.assertEqual(current.state, original.state)
            self.assertNotEqual(current.updated_at, original.updated_at)
            fresh["original-second-query"] = current
            self.assertIs(transfer.for_leaf(), fresh)
            transfer.close()
