"""A live tool's private catalog derivation never replaces fresh binding facts."""

import json
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.app.services.governance.connections.catalog import saved_observations
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    SQLiteCatalogOperationStore,
)
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    static_mcp_recipient_acceptance_id,
)
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.remote_storage.fixture import RemoteExecutionFixture
from tests.support.agents.performance.budgets import statement_executions
from tests.support.agents.performance.timer import StageTimer


class SQLiteToolPromptObservationTests(RemoteExecutionFixture, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen

    def test_hosted_prompt_retries_only_one_unentered_storage_read(self):
        from threading import Event
        from uuid import uuid4

        from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
        from branespace.app.services.agents.tools.preparation.observations import (
            PendingInputCancellation,
        )
        from branespace.data_layer.common.transactions.connections import ConnectionOwner
        from branespace.kernel.ports.substrate.transactions import (
            TransactionAdmissionBusy,
            TransactionError,
        )
        from tools.repository.repository_paths import REPOSITORY_ROOT

        service = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
            storage_provider=self.provider,
        )
        self.addCleanup(service.close)
        created = service.create_session(
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )
        stop = Event()
        check = PendingInputCancellation(created.session.session_id, None, str(uuid4()), stop)
        history = self.generation._publication_metadata.history

        def observations(cancellation=check):
            return PreparationObservations(
                provider=self.provider,
                history=history,
                require_local=lambda: None,
                read_cancellation=cancellation,
            )

        reserve = ConnectionOwner._reserve
        attempts = []

        def transient(pool, **options):
            if not options["confirmation"]:
                attempts.append(True)
                if len(attempts) == 1:
                    raise TransactionAdmissionBusy("before entry")
            return reserve(pool, **options)

        with observations() as owner:
            with (
                patch.object(ConnectionOwner, "_reserve", transient),
                owner.stage(host_only=True) as stage,
            ):
                self.assertIsNotNone(stage.session)
            self.assertEqual(len(attempts), 2)
            with patch.object(
                ConnectionOwner, "_reserve", side_effect=TransactionAdmissionBusy
            ) as busy:
                with self.assertRaises(TransactionAdmissionBusy), owner.stage(host_only=True):
                    self.fail("entered another refused read")
                self.assertEqual(busy.call_count, 1)

        for mode, expected_attempts in (
            ("sustained", 2),
            ("cancelled", 1),
            ("ordinary", 1),
            ("unhosted", 1),
        ):
            with (
                self.subTest(mode=mode),
                observations(None if mode == "unhosted" else check) as owner,
            ):
                stop.clear()

                def refused(*args, cancel=mode == "cancelled", **kwargs):
                    if cancel:
                        stop.set()
                    raise TransactionAdmissionBusy("before entry")

                with patch.object(ConnectionOwner, "_reserve", side_effect=refused) as busy:
                    expected = ValueError if mode == "cancelled" else TransactionAdmissionBusy
                    with (
                        self.assertRaises(expected) as failure,
                        owner.stage(host_only=mode != "ordinary"),
                    ):
                        self.fail("entered refused read")
                    self.assertEqual(busy.call_count, expected_attempts)
                    if mode == "cancelled":
                        self.assertIsNone(failure.exception.__context__)

        stop.clear()
        entries = []
        injected = TransactionAdmissionBusy("after entry")
        with (
            observations() as owner,
            self.assertRaises(TransactionError) as failure,
            owner.stage(host_only=True),
        ):
            entries.append(True)
            raise injected
        self.assertIs(type(failure.exception), TransactionError)
        self.assertIs(failure.exception.__cause__, injected)
        self.assertEqual(entries, [True])
        self.assertFalse(owner._retried_host_read)

    def test_invocation_owner_discards_facts_after_failed_phase_or_cleanup(self):
        history = self.generation._publication_metadata.history
        observed = self.enterContext(
            PreparationObservations(
                provider=self.provider, history=history, require_local=lambda: None
            )
        )
        storage = RunStorage(self.provider, history)
        self.addCleanup(storage.close)
        with storage.observe_prompt(observed):
            for method in (storage.read, storage.write, storage._tool_revalidation_readback):
                for cleanup in (False, True):
                    with (
                        self.subTest(method=method.__name__, cleanup=cleanup),
                        self.assertRaises(RuntimeError),
                        (
                            method()
                            if method == storage._tool_revalidation_readback
                            else method("fixture_failed_observation")
                        ) as phase,
                    ):
                        observed.read_in_session(
                            phase.session, ("fixture",), lambda: 1, dependency="catalog"
                        )
                        self.assertTrue(observed._prompt_answers)
                        if cleanup:
                            phase.session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)
                        else:
                            raise RuntimeError("fixture phase failure")
                    self.assertFalse(observed._prompt_answers)
        self.assertIsNone(storage._prompt_observations)

    def warm(self):
        self.arrange_profile()
        self.observed = self.enterContext(PreparationObservations.for_profile(self.profile))
        (self.prepared,) = self.profile.remote_tools
        self.builds = 0
        code = saved_observations._materialize_public_saved.__code__
        previous = sys.getprofile()

        def count(frame, event, _):
            if frame.f_code is code and event == "call":
                self.builds += 1

        self.addCleanup(sys.setprofile, previous)
        sys.setprofile(count)
        first, second = self.read(), self.read()
        self.assertEqual(first.selection, second.selection)
        self.assertEqual(self.builds, 1)

    def read(self):
        return self.prepared._binding_observation(
            maintenance=True, admitted_run=True, _prompt_observations=self.observed
        )

    def corrupt(self, *, external):
        self.warm()
        sql = (
            "UPDATE connections SET status='disabled', disabled_at=created_at WHERE connection_id=?"
        )
        values = (self.connection.connection_id,)
        if external:
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); "
                    "c.execute(sys.argv[2],json.loads(sys.argv[3])); c.commit(); c.close()",
                    str(database_path(self.home)),
                    sql,
                    json.dumps(values),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            with self.provider.session() as storage, storage.transaction():
                storage._connection.execute(sql, values)
        with self.assertRaises(RuntimeError):
            self.read()
        self.assertFalse(self.source.requests())

    def test_local_binding_change_refuses_next_tool_exit(self):
        self.corrupt(external=False)

    def test_other_process_binding_change_refuses_next_tool_exit(self):
        self.corrupt(external=True)

    def test_operation_end_discards_private_derivation(self):
        self.warm()
        self.observed.close()
        with self.assertRaises(RuntimeError):
            self.read()

    def corrupt_catalog_graph(self, *, external):
        self.warm()
        revision = self.prepared.binding.payload["observed_catalog_revision"]
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            original = storage.catalog_operations.historical_observation_at(revision)
        sql = "UPDATE relation_participants SET target_id=? WHERE relation_id=? AND role='grant'"
        values = ("missing-parent-event", original.record.payload["operation_id"])
        if external:
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); "
                    "c.execute(sys.argv[2],json.loads(sys.argv[3])); c.commit(); c.close()",
                    str(database_path(self.home)),
                    sql,
                    json.dumps(values),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            with self.provider.session() as storage, storage.transaction():
                storage._connection.execute(sql, values)
        with self.assertRaises(RuntimeError):
            self.read()
        self.assertFalse(self.source.requests())

    def test_local_catalog_graph_change_refuses_next_tool_exit(self):
        self.corrupt_catalog_graph(external=False)

    def test_other_process_catalog_graph_change_refuses_next_tool_exit(self):
        self.corrupt_catalog_graph(external=True)

    def count_catalog_reads(self, *, generic=False):
        timer = StageTimer(capture_statement_callsites=True)
        timer.watch(LeaseConnection._invoke_native, kind="statement", label="native_statement")
        with timer:
            if generic:
                value = self.prepared.binding.payload
                result = self.discovery._saved_run_source_observation_at(
                    value["observed_catalog_revision"],
                    value["remote_client_options_snapshot_id"],
                    readiness_revision=value["observed_catalog_revision"],
                    maintenance=True,
                    _prompt_observations=self.observed,
                )
            else:
                result = self.read()
        self.assertIsNotNone(result)
        return timer.snapshot()

    def assert_catalog_acquisition_reused(self, *, generic):
        self.arrange_profile()
        self.observed = self.enterContext(PreparationObservations.for_profile(self.profile))
        (self.prepared,) = self.profile.remote_tools
        first = self.count_catalog_reads(generic=generic)
        repeated = self.count_catalog_reads(generic=generic)
        graph = (
            "branespace.data_layer.sqlite.governance.connections.remote_catalog:saved_observation_lineage"
            if generic
            else "branespace.data_layer.common.agent_custody.graph_sets.catalogs:read_public_saved_binding_facts"
        )
        guard = "branespace.data_layer.common.agent_custody.graph_sets.catalog_bindings:saved_binding_guard"
        self.assertGreater(statement_executions(first, source_sites=(graph,)), 0)
        self.assertEqual(statement_executions(repeated, source_sites=(graph,)), 0)
        self.assertEqual(statement_executions(repeated, source_sites=(guard,)), 1)
        self.assertLess(statement_executions(repeated), statement_executions(first))

    def test_public_repeat_reuses_database_acquisition_and_keeps_direct_binding_read(self):
        self.assert_catalog_acquisition_reused(generic=False)

    def test_generic_repeat_reuses_database_acquisition_and_keeps_direct_binding_read(self):
        self.assert_catalog_acquisition_reused(generic=True)

    def test_admitted_catalog_facts_fall_back_in_ordinary_submission_writer(self):
        self.arrange_profile()
        self.observed = self.enterContext(PreparationObservations.for_profile(self.profile))
        (self.prepared,) = self.profile.remote_tools
        self.count_catalog_reads(generic=True)
        value = self.prepared.binding.payload
        with self.provider.session() as storage, storage.transaction() as scope:
            self.assertFalse(storage.catalog_operations.can_read_saved_binding_guard())
            result = self.discovery._saved_run_source_observation_at(
                value["observed_catalog_revision"],
                value["remote_client_options_snapshot_id"],
                readiness_revision=value["observed_catalog_revision"],
                maintenance=True,
                _prompt_observations=self.observed,
                _storage_session=storage,
                _transaction_scope=scope,
            )
        self.assertEqual(result.selection.connection_id, self.connection.connection_id)
        self.assertFalse(self.source.requests())

    def test_late_native_guard_loss_uses_full_current_validators(self):
        from branespace.app.services.governance.connections.catalog.prompt_observation import (
            saved_preparation,
        )

        self.arrange_profile()
        self.observed = self.enterContext(PreparationObservations.for_profile(self.profile))
        (self.prepared,) = self.profile.remote_tools
        value = self.prepared.binding.payload
        run = RunStorage(self.provider, self.observed.history)
        self.addCleanup(run.close)
        for generic in (True, False):
            with self.subTest(generic=generic), run.read("fixture_guard_transition") as phase:
                store = phase.session.catalog_operations
                self.assertTrue(store.can_read_saved_binding_guard())
                code = (
                    saved_preparation if generic else saved_observations._materialize_public_saved
                ).__code__
                changed, full_reads = [], []
                full = SQLiteCatalogOperationStore.saved_observation_with_readiness_and_authorization.__code__
                previous = sys.getprofile()

                def observe(
                    frame,
                    event,
                    _,
                    *,
                    code=code,
                    changed=changed,
                    store=store,
                    phase=phase,
                    full=full,
                    full_reads=full_reads,
                ):
                    if event == "return" and frame.f_code is code and not changed:
                        changed.append(True)
                        # Same facts and native writer, but an unsupported optional
                        # memo composition after metadata materialization.
                        store._events._transactions = phase.session.transactions
                    if changed and event == "call" and frame.f_code is full:
                        full_reads.append(True)

                try:
                    sys.setprofile(observe)
                    result = self.discovery._saved_run_source_observation_at(
                        value["observed_catalog_revision"],
                        value["remote_client_options_snapshot_id"],
                        readiness_revision=value["observed_catalog_revision"],
                        maintenance=True,
                        _source_id=None if generic else value["source_id"],
                        _prompt_observations=self.observed,
                        _storage_session=phase.session,
                    )
                finally:
                    sys.setprofile(previous)
                    store._events._transactions = None
                self.assertEqual(result.selection.connection_id, self.connection.connection_id)
                self.assertTrue(changed)
                self.assertTrue(full_reads)

    def test_static_recipient_invalidation_refuses_next_exit_after_graph_reuse(self):
        self.arrange_profile(static=True)
        self.observed = self.enterContext(PreparationObservations.for_profile(self.profile))
        (self.prepared,) = self.profile.remote_tools
        self.count_catalog_reads(generic=True)
        repeated = self.count_catalog_reads(generic=True)
        graph = "branespace.data_layer.sqlite.governance.connections.remote_catalog:saved_observation_lineage"
        self.assertEqual(statement_executions(repeated, source_sites=(graph,)), 0)
        with self.provider.session() as storage, storage.transaction() as scope:
            accepted = storage.recipient_acceptance.get(
                static_mcp_recipient_acceptance_id(**self.query)
            )
            storage.recipient_acceptance.invalidate(scope=scope, expected=accepted)
        with self.assertRaises(RuntimeError):
            self.read()
        self.assertFalse(self.source.requests())

    def test_substituted_binding_reader_cannot_borrow_previous_catalog_acquisition(self):
        self.arrange_profile()
        self.observed = self.enterContext(PreparationObservations.for_profile(self.profile))
        (self.prepared,) = self.profile.remote_tools
        self.count_catalog_reads()

        def unsupported(_store, _original):
            return NotImplemented

        with patch.object(SQLiteCatalogOperationStore, "saved_binding_guard", unsupported):
            repeated = self.count_catalog_reads()
        graph = (
            "branespace.data_layer.sqlite.governance.connections.remote_catalog:"
            "saved_observation_with_readiness_and_authorization"
        )
        self.assertGreater(statement_executions(repeated, source_sites=(graph,)), 0)
