"""The closed initial-consent preparation owns one coherent metadata read."""

import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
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
    expire_during_cleanup,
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

    def test_web_initial_metadata_and_final_turn_check_share_one_writer(self):
        prepared, _, acquisitions = self.prepare()
        self.assertEqual(len(acquisitions), 1)
        self.assertEqual(prepared.prepare_result.plan.payload["command_origin"], "local.http")
        with (
            self.case.sessions._execution.provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(tuple(job.id for job in session.runtime.list_jobs()), self.jobs_before)
            self.assertEqual(session.turns.get(self.turn.turn_id), self.turn)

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

    def test_web_initial_writer_withholds_result_after_failed_cleanup(self):
        _, inputs, _ = self.prepare()
        lease, reached = ConnectionOwner.lease, []

        @contextmanager
        @wraps(lease)
        def fail_cleanup(owner, *args, **kwargs):
            with lease(owner, *args, **kwargs) as connection:
                yield connection
            reached.append(True)
            raise RuntimeError("synthetic writer cleanup failure")

        with (
            patch.object(ConnectionOwner, "lease", fail_cleanup),
            self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
        ):
            initial._prepare_initial_consent(**inputs)
        self.assertEqual(reached, [True])

    def test_custom_web_materializer_keeps_ordinary_preparation(self):
        _, inputs, _ = self.prepare()
        body, joined = initial._prepare_initial_consent_in_storage, []

        def observe(**arguments):
            joined.append(arguments["_storage_session"] is not None)
            return body(**arguments)

        def refuse(**arguments):
            raise ValueError("synthetic custom construction refusal")

        with (
            patch.object(initial, "_prepare_initial_consent_in_storage", observe),
            patch.object(initial, "prepare_function_tool_construction", refuse),
            self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
        ):
            initial._prepare_initial_consent(**inputs)
        self.assertEqual(joined, [False])

    def test_web_initial_callbacks_lend_existing_prompt_owner_without_retaining_session(self):
        from branespace.app.services.agents.runs.function_tools.preparation.authority import (
            capture_function_tool_initial_authority,
        )

        observed = self.roles._observations
        self.assertIsNotNone(observed)
        preparation_code = initial._prepare_initial_consent_in_storage.__code__
        binding_code = PreparedFunctionToolProfile.require_binding_current.__code__
        prepared_sessions, binding_sessions = [], []
        previous = sys.getprofile()

        def inspect_call(frame, event, arg):
            if event != "call":
                return
            if frame.f_code is preparation_code:
                session = frame.f_locals.get("_storage_session")
                self.assertIsNotNone(session)
                self.assertIs(session._prompt_observations, observed)
                prepared_sessions.append(session)
            elif frame.f_code is binding_code:
                session = frame.f_locals.get("storage_session")
                if session is not None:
                    self.assertIs(session._prompt_observations, observed)
                    binding_sessions.append(session)

        sys.setprofile(inspect_call)
        try:
            prepared, _, _ = self.prepare()
            prepared.require_current()
            capture_function_tool_initial_authority(prepared)
        finally:
            sys.setprofile(previous)
        self.assertEqual(len(prepared_sessions), 1)
        self.assertGreaterEqual(len(binding_sessions), 3)
        self.assertTrue(
            all(
                session._prompt_observations is None
                for session in (*prepared_sessions, *binding_sessions)
            )
        )
        self.assertFalse(observed._closed)

    def test_web_initial_rejects_prompt_owner_from_another_provider(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        _, inputs, _ = self.prepare()
        observed = self.roles._observations
        source = inputs["_conversation_source"]
        with PreparationObservations(
            provider=replace(observed.provider),
            history=observed.history,
            require_local=lambda: None,
        ) as foreign:
            source = replace(
                source, context_owner=replace(source.context_owner, prompt_observations=foreign)
            )
            with self.assertRaises(initial.FunctionToolInitialConsentUnavailable):
                initial._prepare_initial_consent(**{**inputs, "_conversation_source": source})
        with (
            self.case.sessions._execution.provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(tuple(job.id for job in session.runtime.list_jobs()), self.jobs_before)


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

    def test_initial_preparation_joins_final_currentness_to_its_turn_writer(self):
        _, acquisitions = self.capture()
        self.assertEqual(len(acquisitions), 2)  # Metadata read, then fresh turn writer.
        self.assertEqual(self.case.source.requests(), [])
        self.assertFalse(self.case.source.computer_calls.exists())
        with self.case.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.list_jobs(), ())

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

    def test_supplied_generation_callback_runs_outside_joined_read(self):
        self._assert_generation_callback(restores=False)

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

    def test_custom_binding_keeps_original_refusal(self):
        self.custom_bind_refusal(restores=False)

    def test_self_restoring_binding_keeps_original_refusal(self):
        self.custom_bind_refusal(restores=True)

    def test_custom_consent_validation_keeps_original_call_shape(self):
        inputs, _ = self.capture()
        reached = []

        def refuse(consent, **arguments):
            reached.append(True)
            self.assertNotIn("_storage_session", arguments)
            raise initial.FunctionToolInitialConsentUnavailable("synthetic consent refusal")

        with (
            patch.object(initial.PreparedFunctionToolInitialConsent, "require_current", refuse),
            self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
        ):
            initial._prepare_initial_consent(**inputs)
        self.assertEqual(reached, [True])
        self.assertEqual(self.case.source.requests(), [])

    def test_current_catalog_invalidation_withholds_preparation(self):
        inputs, _ = self.capture()
        journal = inputs["profile"].remote_tools[0]._binding_observation().journal
        identity = journal.record.payload["operation_id"]
        with self.case.reopen().session() as writer, writer.transaction():
            head = writer.events.head_sequence()
            cursor = writer._connection.execute(
                "DELETE FROM relation_adjacency WHERE relation_id = ?",
                (identity,),
            )
            try:
                self.assertGreater(cursor.rowcount, 0)
            finally:
                cursor.close()
            self.assertEqual(writer.events.head_sequence(), head)
        try:
            with self.assertRaises(initial.FunctionToolInitialConsentUnavailable):
                initial._prepare_initial_consent(**inputs)
            self.assertEqual(self.case.source.requests(), [])
            with self.case.reopen().session(readonly=True) as reader, reader.read_snapshot():
                self.assertEqual(reader.runtime.list_jobs(), ())
        finally:
            with self.case.reopen().session() as writer, writer.transaction() as scope:
                self.assertEqual(
                    writer.catalog_operations.rebuild(
                        scope=scope,
                        operation_id=identity,
                    ),
                    journal,
                )

    def test_read_transaction_replacement_attempt_withholds_preparation(self):
        import sqlite3
        import sys

        inputs, _ = self.capture()
        inputs.pop("_expected_unbound_turn")  # Exercise standalone read-only preparation.
        code = initial._prepare_initial_consent_in_storage.__code__
        reached = []

        def replace_transaction(frame, event, result):
            if event != "return" or frame.f_code is not code or reached:
                return
            try:
                connection = frame.f_locals["_storage_session"]._connection
                connection.execute("ROLLBACK").close()
                connection.execute("BEGIN").close()
            except sqlite3.DatabaseError:
                reached.append("refused")
                raise
            reached.append("replaced")

        previous = sys.getprofile()
        sys.setprofile(replace_transaction)
        try:
            with self.assertRaises(initial.FunctionToolInitialConsentUnavailable):
                initial._prepare_initial_consent(**inputs)
        finally:
            sys.setprofile(previous)
        self.assertEqual(reached, ["refused"])
        self.assertEqual(self.case.source.requests(), [])

    def test_failed_read_cleanup_withholds_preparation(self):
        inputs, _ = self.capture()
        read, reached = _initial_observation().profile_read_session, []

        @contextmanager
        def cleanup_failure(*args):
            with read(*args) as session:
                yield session
            reached.append(True)
            raise RuntimeError("synthetic read cleanup failure")

        with (
            patch.object(_initial_observation(), "profile_read_session", cleanup_failure),
            self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
        ):
            initial._prepare_initial_consent(**inputs)
        self.assertEqual(reached, [True])
        self.assertEqual(self.case.source.requests(), [])

    def test_supplied_options_clock_keeps_ordinary_preparation(self):
        inputs, _ = self.capture()
        options, reached = self.case.catalog_authority._options, []
        with active_read(_initial_observation(), "profile_read_session") as active:

            def clock():
                reached.append(bool(active))
                raise RuntimeError("Synthetic supplied clock refusal.")

            with (
                patch.object(options, "_clock", clock),
                self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
            ):
                initial._prepare_initial_consent(**inputs)
        self.assertEqual(reached, [False])
        self.assertEqual(self.case.source.requests(), [])

    def test_inherited_catalog_refusal_keeps_ordinary_preparation(self):
        inputs, _ = self.capture()
        catalog = inputs["computer"]._catalog
        for name in (
            "_require_live_preparation_locked",
            "_require_current_challenge_runtime_identity_locked",
        ):
            with self.subTest(name=name):
                reached = []
                with active_read(_initial_observation(), "profile_read_session") as active:

                    def refuse(owner, *args, reached=reached, active=active):
                        reached.append((owner is catalog, bool(active)))
                        raise ValueError("Synthetic inherited custody refusal.")

                    with (
                        patch.object(type(catalog), name, refuse),
                        self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
                    ):
                        initial._prepare_initial_consent(**inputs)
                self.assertEqual(reached, [(True, False)])
        self.assertEqual(self.case.source.requests(), [])

    def _assert_cleanup_expiry(self, *, backwards):
        inputs, _ = self.capture()
        with (
            expire_during_cleanup(
                self.case, _initial_observation(), "profile_read_session", backwards=backwards
            ) as closed,
            self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
        ):
            initial._prepare_initial_consent(**inputs)
        self.assertEqual(closed, [True])
        self.assertEqual(self.case.source.requests(), [])

    def test_cleanup_preserves_the_fresh_monotonic_cutoff(self):
        self._assert_cleanup_expiry(backwards=False)

    def test_cleanup_rejects_wall_time_before_the_observation(self):
        self._assert_cleanup_expiry(backwards=True)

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

    def test_replaced_initial_materializer_keeps_ordinary_call(self):
        inputs, _ = self.capture()
        reached = []
        with active_read(_initial_observation(), "profile_read_session") as active:

            def refuse(**arguments):
                reached.append(bool(active))
                self.assertIsNone(arguments["selection"])
                raise ValueError("Synthetic construction materializer refusal.")

            with (
                patch.object(initial, "prepare_function_tool_construction", refuse),
                self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
            ):
                initial._prepare_initial_consent(**inputs)
        self.assertEqual(reached, [False])
        self.assertEqual(self.case.source.requests(), [])

    def test_replaced_scalar_catalog_materializer_keeps_ordinary_call(self):
        from branespace.app.services.governance.connections.catalog import participants

        inputs, _ = self.capture()
        reached = []
        with active_read(_initial_observation(), "profile_read_session") as active:

            def refuse(*arguments, **keywords):
                reached.append(bool(active))
                raise ValueError("Synthetic scalar catalog materializer refusal.")

            with (
                patch.object(participants, "prepare_catalog_participants", refuse),
                self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
            ):
                initial._prepare_initial_consent(**inputs)
        self.assertEqual(reached, [False])
        self.assertEqual(self.case.source.requests(), [])

    def test_replaced_mount_scope_keeps_ordinary_call(self):
        inputs, _ = self.capture()
        mounted, reached = inputs["profile"].mounted_runtime, []
        with active_read(_initial_observation(), "profile_read_session") as active:

            def refuse(owner):
                reached.append((owner is mounted, bool(active)))
                raise ValueError("Synthetic mounted scope refusal.")

            with (
                patch.object(type(mounted), "open_operation_scope", refuse),
                self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
            ):
                initial._prepare_initial_consent(**inputs)
        self.assertEqual(reached, [(True, False)])
        self.assertEqual(self.case.source.requests(), [])
