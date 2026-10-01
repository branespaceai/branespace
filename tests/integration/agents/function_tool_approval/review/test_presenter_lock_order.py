"""Real presenter and runtime gates, with bounded cleanup of the old lock cycle."""

import hmac
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event, Thread, get_ident
from unittest.mock import patch

from branespace.app.runtime.plugins import snapshot_imports
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from tests.integration.agents.function_tool_approval.review import test_remote_review as fixture


class FunctionToolPresenterLockOrderTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.RemoteToolOperationReviewTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def assert_currentness_can_read_presenter_while_admission_waits(self, operation):
        gate_held, waiting = Event(), Event()
        original_gate = snapshot_imports._PLUGIN_RUNTIME_IMPORT_LOCK
        caller = get_ident()
        result, failures = [], []

        # The observer must have one context per entry, including nested runtime
        # callbacks. Its only change to the real reentrant gate is notification.
        class Gate:
            def __enter__(self):
                if get_ident() == caller:
                    waiting.set()
                original_gate.acquire()

            def __exit__(self, *args):
                original_gate.release()

        def other_run():
            try:
                with (
                    closing(connect_existing_database(database_path(self.f.h.home))) as db,
                    runtime_currentness_transaction(SQLiteUnitOfWork(db)),
                ):
                    gate_held.set()
                    if not waiting.wait(5):
                        raise AssertionError("admission did not reach the runtime gate")
                    # Bound the reproduction: on old code the other Run owns
                    # this lock while waiting for our runtime gate. Release
                    # the gate after observing the cycle so neither hangs.
                    acquired = self.f.registry._lock.acquire(timeout=1)
                    result.append(acquired)
                    if acquired:
                        self.f.registry._lock.release()
                        self.assertIsNotNone(
                            self.f.registry.resolve_tool_operation_session(
                                job_id=self.f.h.job.id,
                                presenter_session_id=self.f.session.presenter_session_id,
                            )
                        )
            except BaseException as exc:
                failures.append(exc)
                gate_held.set()

        with patch.object(snapshot_imports, "_PLUGIN_RUNTIME_IMPORT_LOCK", Gate()):
            thread = Thread(target=other_run)
            thread.start()
            try:
                self.assertTrue(gate_held.wait(5))
                value = operation()
            finally:
                waiting.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
        if failures:
            raise failures[0]
        self.assertEqual(result, [True], "presenter→runtime gate opposed runtime→presenter")
        return value

    def test_journal_preparation_does_not_hold_presenter_while_waiting_for_runtime(self):
        review = self.f.owner.prepare(**self.f.command)
        approved = self.f.owner.decide(self.f.proof(review))
        deadline = self.assert_currentness_can_read_presenter_while_admission_waits(
            lambda: self.f.base.journal.preparation_deadline(approved)
        )
        self.assertGreater(deadline, 0)
        self.f.assert_no_tool_move()

    def test_exact_web_decision_does_not_hold_presenter_while_waiting_for_runtime(self):
        self.f.owner.prepare(**self.f.command)
        current = self.f.owner._refresh()
        # Interleave after the preliminary currentness read, at the proof
        # boundary whose callback performs the actual durable approval CAS.
        with patch.object(self.f.owner, "_refresh", return_value=current):
            approved = self.assert_currentness_can_read_presenter_while_admission_waits(
                lambda: self.f.owner.decide(self.f.proof(current))
            )
        self.assertEqual(approved.payload["state"], "approved")
        self.assertEqual(self.f.owner._store.get_by_id(approved.payload["approval_id"]), approved)
        self.f.assert_no_tool_move()

    def test_launch_registration_waits_for_runtime_without_holding_presenter(self):
        signing_input = b"disposable browser registration"
        parent_id = self.f.parent.presenter_session_id
        key = bytes(self.f.registry._sessions[parent_id].key)

        def commit():
            with runtime_currentness_transaction(self.f.h.transactions):
                return "committed"

        result = self.assert_currentness_can_read_presenter_while_admission_waits(
            lambda: self.f.registry.apply_launch_registration_proof(
                presenter_session_id=parent_id,
                signing_input=signing_input,
                launch_presenter_mac="hmac-sha256:"
                + hmac.digest(key, signing_input, "sha256").hex(),
                durable_commit=commit,
            )
        )
        self.assertEqual(result, "committed")

    def test_ordinary_launch_read_is_available_during_unrelated_runtime_callback(self):
        parent = self.f.parent
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            snapshot_imports.plugin_runtime_callback_gate(),
        ):
            future = pool.submit(
                self.f.registry.launch_session_is_active,
                presenter_session_id=parent.presenter_session_id,
                shell_origin=parent.shell_origin,
                actor_id=parent.actor_id,
                authority_scope=parent.authority_scope,
                host_generation_id=parent.host_generation_id,
            )
            self.assertTrue(future.result(timeout=1))
