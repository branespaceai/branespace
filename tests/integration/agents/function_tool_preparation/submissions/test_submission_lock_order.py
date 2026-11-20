"""Web acceptance leaves SQLite's writer free while presenter admission finishes."""

import threading
import unittest
from contextlib import closing, contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins import snapshot_imports
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.personal import function_tools
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as fixture,
)


class FunctionToolSubmissionLockOrderTests(unittest.TestCase):
    def test_presenter_callback_can_commit_before_competing_web_turn_acceptance(self):
        self._exercise_competing_admission(retire_presenter=False)

    def test_presenter_retired_while_waiting_is_revalidated_before_acceptance(self):
        self._exercise_competing_admission(retire_presenter=True)

    def _exercise_competing_admission(self, *, retire_presenter):
        f = fixture.FunctionToolSubmissionTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        roles, presenters = f.web_roles()
        grants = FunctionToolProfileAuthority(profile=roles.profile, computer=roles.computer)
        self.addCleanup(grants.close)
        review = grants.inspect()
        grants.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        parent = presenters.resolve_session(
            presenter_session_id=f.web_session.presenter_session_id,
            shell_origin=f.web_session.shell_origin,
            actor_id=f.web_session.actor_id,
            authority_scope=f.web_session.authority_scope,
            host_generation_id=roles.binding.payload["host_generation_id"],
        )
        job_id = str(uuid4())
        child = presenters.issue_tool_operation_session(
            parent=parent, job_id=job_id, expires_at=parent.expires_at
        )
        binding = presenters.resolve_tool_operation_session(
            job_id=job_id, presenter_session_id=child.presenter_session_id
        )
        ready, presenter_owned, attempted = (threading.Event() for _ in range(3))
        main_thread = threading.get_ident()
        failures, committed = [], []
        original_gate = snapshot_imports._PLUGIN_RUNTIME_IMPORT_LOCK
        original_transaction = SQLiteUnitOfWork.transaction
        original_prepare = function_tools.prepare_submission_owner

        class Gate:
            def __enter__(self):
                if threading.get_ident() == main_thread and ready.is_set():
                    attempted.set()
                original_gate.acquire()

            def __exit__(self, *_args):
                original_gate.release()

        @contextmanager
        def observe_transaction(manager, *args, **kwargs):
            with original_transaction(manager, *args, **kwargs) as scope:
                if threading.get_ident() == main_thread and ready.is_set():
                    # Old acceptance acquires the writer without the runtime
                    # gate. Let the competing callback expose that inversion.
                    attempted.set()
                yield scope

        def before_acceptance(*args, **kwargs):
            owner = original_prepare(*args, **kwargs)
            ready.set()
            if not presenter_owned.wait(3):
                raise AssertionError("presenter callback did not enter")
            return owner

        def competing_admission():
            try:
                with closing(
                    connect_existing_database(
                        database_path(f.sessions.app_home), busy_timeout_ms=250
                    )
                ) as connection:
                    if not ready.wait(3):
                        raise AssertionError("submission did not reach admission")

                    def admitted():
                        presenter_owned.set()
                        if not attempted.wait(3):
                            raise AssertionError("submission did not attempt admission")
                        with runtime_currentness_transaction(SQLiteUnitOfWork(connection)):
                            self.assertTrue(connection.in_transaction)
                        committed.append(True)

                    # The actual journal uses this gate before presenter custody,
                    # with its durable admission inside the guarded callback.
                    with snapshot_imports.plugin_runtime_callback_gate():
                        presenters.run_while_tool_operation_session_active(
                            job_id=job_id, binding=binding, operation=admitted
                        )
                        if retire_presenter:
                            # Retire after the guarded child callback returns,
                            # while the waiting submission cannot enter yet.
                            presenters.close()
            except BaseException as error:
                failures.append(error)
            finally:
                presenter_owned.set()

        before = f.f.harness.events.list_events()
        thread = threading.Thread(target=competing_admission)
        with (
            patch.object(snapshot_imports, "_PLUGIN_RUNTIME_IMPORT_LOCK", Gate()),
            patch.object(SQLiteUnitOfWork, "transaction", observe_transaction),
            patch.object(function_tools, "prepare_submission_owner", before_acceptance),
        ):
            thread.start()
            try:
                if retire_presenter:
                    with self.assertRaises(fixture.AgentSessionError):
                        f.submit_web(roles)
                else:
                    result, claimed = f.submit_web(roles)
            finally:
                attempted.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(committed, [True])
        if retire_presenter:
            self.assertEqual(f.f.harness.events.list_events(), before)
            self.assertIsNone(f.sessions.claim_next_turn(generation_id=str(uuid4())))
        else:
            self.assertFalse(result.duplicate)
            self.assertEqual(claimed.state, "running")
            self.assertEqual(claimed.revision, 2)
        self.assertEqual(f.f.harness.requests(), [])
        self.assertFalse(f.f.harness.computer_calls.exists())
