"""The closed initial-consent preparation owns one coherent metadata read."""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from functools import wraps
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins import snapshot_imports
from branespace.app.services.agents.runs.function_tools.preparation import initial
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileUnavailable,
    PreparedFunctionToolProfile,
)
from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from tests.integration.agents.function_tools.remote_storage import test_launch
from tests.integration.agents.function_tools.write_ownership.read_preparation import (
    active_read,
    generation_refusal,
)


def _initial_observation():
    # Keep the exact positive one-read control loadable against the parent.
    from branespace.app.services.agents.runs.function_tools.preparation import initial_observation

    return initial_observation


class WebInitialTurnPreparationTests(unittest.TestCase):
    def setUp(self):
        from tests.integration.agents.function_tool_preparation.submissions import test_submission

        self.fixture = test_submission
        self.case = test_submission.FunctionToolSubmissionTests("runTest")
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.roles, _ = self.case.web_roles()
        authority = test_submission.FunctionToolProfileAuthority(
            profile=self.roles.profile, computer=self.roles.computer
        )
        self.addCleanup(authority.close)
        review = authority.inspect()
        authority.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        _, self.turn = self.case.submit_web(self.roles)
        with (
            self.case.sessions._execution.provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.jobs_before = tuple(job.id for job in session.runtime.list_jobs())

    def prepare(self):
        prepare, lease = initial._prepare_initial_consent, ConnectionOwner.lease
        captured, active, acquisitions = [], [], []

        def observe(**inputs):
            captured.append(inputs)
            active.append(True)
            try:
                return prepare(**inputs)
            finally:
                active.pop()

        @contextmanager
        @wraps(lease)
        def counted(owner, *args, **kwargs):
            if active:
                acquisitions.append(owner)
            with lease(owner, *args, **kwargs) as connection:
                yield connection

        _, request, _ = self.fixture.consent_fixture.payloads(self.turn.execution_profile)
        with (
            patch.object(initial, "_prepare_initial_consent", observe),
            patch.object(ConnectionOwner, "lease", counted),
        ):
            result = self.fixture.prepare_function_tool_web_turn(
                roles=self.roles,
                claimed=self.turn,
                computer_predicates=request["computer_predicates"],
            )
        self.assertEqual(len(captured), 1)
        return result, captured[0], acquisitions

    def test_web_initial_writers_allow_a_concurrent_presenter_to_commit(self):
        prepared, inputs, _ = self.prepare()
        with self.subTest(writer="joined"), self._concurrent_tool_presenter(prepared):
            consent = initial._prepare_initial_consent(**inputs)
            self.assertEqual(consent.binding, prepared.binding)
        with self.subTest(writer="standalone"), self._concurrent_tool_presenter(prepared):
            _initial_observation().require_consent_for_turn(prepared, expected=self.turn, now=None)

    @contextmanager
    def _concurrent_tool_presenter(self, prepared):
        presenter = prepared.computer._web_presenter_context_for_operation_approval()
        registry = presenter.registry
        job_id = str(uuid4())
        child = registry.issue_tool_operation_session(
            parent=presenter.session, job_id=job_id, expires_at=presenter.session.expires_at
        )
        binding = registry.resolve_tool_operation_session(
            job_id=job_id, presenter_session_id=child.presenter_session_id
        )
        main_thread = threading.get_ident()
        selected_database = database_path(self.case.sessions.app_home)

        holding, approaching = threading.Event(), threading.Event()

        class ObservedLock:
            def __init__(self, lock):
                self.lock = lock

            def __enter__(self):
                if threading.get_ident() == main_thread:
                    approaching.set()
                return self.lock.__enter__()

            def __exit__(self, *exc):
                return self.lock.__exit__(*exc)

        def write_event():
            holding.set()
            self.assertTrue(approaching.wait(5))
            with (
                closing(
                    connect_existing_database(selected_database, busy_timeout_ms=250)
                ) as connection,
                SQLiteUnitOfWork(connection).transaction(),
            ):
                return SQLiteEventStore(connection).append(
                    source="fixture.presenter",
                    event_type="fixture.presenter.committed",
                    actor_id=None,
                    payload={},
                )

        def concurrent_tool():
            with snapshot_imports.plugin_runtime_callback_gate():
                return registry.run_while_tool_operation_session_active(
                    job_id=job_id, binding=binding, operation=write_event
                )

        with (
            ThreadPoolExecutor(1) as pool,
            patch.object(registry, "_lock", ObservedLock(registry._lock)),
            patch.object(
                snapshot_imports,
                "_PLUGIN_RUNTIME_IMPORT_LOCK",
                ObservedLock(snapshot_imports._PLUGIN_RUNTIME_IMPORT_LOCK),
            ),
        ):
            tool = pool.submit(concurrent_tool)
            self.assertTrue(holding.wait(5))
            try:
                yield
            finally:
                approaching.set()
            self.assertEqual(tool.result(5).event_type, "fixture.presenter.committed")

    def test_web_initial_writer_reads_committed_cancellation(self):
        _, inputs, _ = self.prepare()
        self.case.sessions.cancel_turn(
            session_id=self.turn.conversation_id,
            turn_id=self.turn.turn_id,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.case.sessions.app_home}",
            idempotency_key=str(uuid4()),
        )
        with self.assertRaises(initial.FunctionToolInitialConsentUnavailable):
            initial._prepare_initial_consent(**inputs)


class InitialPreparationOwnerTests(unittest.TestCase):
    def setUp(self):
        self.case = test_launch.SQLiteRemoteLaunchTests("runTest")
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.case.arrange_profile()

    def capture(self):
        prepare, lease = initial._prepare_initial_consent, ConnectionOwner.lease
        captured, active, acquisitions = [], [], []

        def observed(**inputs):
            captured.append(inputs)
            active.append(True)
            try:
                return prepare(**inputs)
            finally:
                active.pop()

        @contextmanager
        @wraps(lease)
        def counted(owner, *args, **kwargs):
            if active:
                acquisitions.append(owner)
            with lease(owner, *args, **kwargs) as connection:
                yield connection

        with (
            patch.object(initial, "_prepare_initial_consent", observed),
            patch.object(ConnectionOwner, "lease", counted),
        ):
            self.case.prepare_owner()
        self.assertEqual(len(captured), 1)
        return captured[0], acquisitions

    def _assert_generation_callback(self, *, restores):
        inputs, _ = self.capture()
        with (
            generation_refusal(
                inputs["profile"], _initial_observation(), "profile_read_session", restores=restores
            ) as reached,
            self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
        ):
            initial._prepare_initial_consent(**inputs)
        self.assertEqual(reached, [False])
        self.assertEqual(self.case.source.requests(), [])
        with self.case.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.list_jobs(), ())

    def test_self_restoring_generation_callback_runs_outside_joined_read(self):
        self._assert_generation_callback(restores=True)

    def custom_bind_refusal(self, *, restores):
        inputs, _ = self.capture()
        original, reached = PreparedFunctionToolProfile.bind, []

        def refuse(profile, **arguments):
            reached.append(True)
            if restores:
                PreparedFunctionToolProfile.bind = original
            self.assertNotIn("_storage_session", arguments)
            raise FunctionToolProfileUnavailable("synthetic custom binding refusal")

        with (
            patch.object(PreparedFunctionToolProfile, "bind", refuse),
            self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
        ):
            initial._prepare_initial_consent(**inputs)
        self.assertEqual(reached, [True])
        self.assertEqual(self.case.source.requests(), [])
        with self.case.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.list_jobs(), ())

    def test_self_restoring_binding_keeps_original_refusal(self):
        self.custom_bind_refusal(restores=True)

    def test_self_restoring_profile_field_uses_ordinary_preparation(self):
        inputs, _ = self.capture()
        descriptor = PreparedFunctionToolProfile.__dict__["_configuration"]
        reached = []
        with active_read(_initial_observation(), "profile_read_session") as active:

            def read(profile):
                reached.append(bool(active))
                PreparedFunctionToolProfile._configuration = descriptor
                return descriptor.__get__(profile, PreparedFunctionToolProfile)

            with patch.object(PreparedFunctionToolProfile, "_configuration", property(read)):
                result = initial._prepare_initial_consent(**inputs)
        self.assertEqual(reached, [False])
        self.assertIs(result.profile, inputs["profile"])
        self.assertEqual(self.case.source.requests(), [])

    def test_self_restoring_catalog_field_uses_ordinary_preparation(self):
        inputs, _ = self.capture()
        catalog = inputs["profile"].remote_tools[0]._catalog
        kind, reached = type(catalog), []
        self.assertNotIn("_authority", vars(kind))
        with active_read(_initial_observation(), "profile_read_session") as active:

            def read(owner):
                reached.append(bool(active))
                delattr(kind, "_authority")
                return object.__getattribute__(owner, "__dict__")["_authority"]

            kind._authority = property(read)
            try:
                result = initial._prepare_initial_consent(**inputs)
            finally:
                if "_authority" in vars(kind):
                    delattr(kind, "_authority")
        self.assertEqual(reached, [False])
        self.assertIs(result.profile, inputs["profile"])
        self.assertEqual(self.case.source.requests(), [])
