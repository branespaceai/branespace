"""HTTP publication and restarted private-corpus work against selected Core storage."""

import asyncio
import os
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.memory.revectorizations.execution.reacquisition as reacquisition
import branespace.app.services.memory.revectorizations.operator.start as start
import branespace.app.services.memory.revectorizations.provider.checkpoints as checkpoints
from branespace.app.server.features.memory.composition import AppMemoryRevectorizationEndpoint
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.memory.revectorizations.execution.driver import (
    _MemoryRevectorizationDriver,
)
from branespace.app.services.memory.revectorizations.execution.wake_worker import (
    MemoryRevectorizationWakeSubmissionResult,
    MemoryRevectorizationWakeSubmissionState,
)
from branespace.app.services.models.embedding.bindings import (
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.substrate_inspection.work.queries import read_background_work
from branespace.kernel.domain.extensions.runtime import JOB_STATE_CHANGED_EVENT_TYPE
from tests.integration.memory.revectorization_execution import (
    test_memory_revectorization_runner as runner_tests,
)
from tests.integration.memory.revectorization_lifecycle import (
    test_http_memory_revectorizations as http,
)
from tests.integration.substrate.persistence import test_runtime_storage as storage
from tests.support.memory.revectorization.start import (
    CONNECTION_TYPE_ID,
    MEMORY_PROVIDER_ID,
    MEMORY_SCOPE_ID,
    _build_fixture,
    _insert_active_generation,
    _install_handler,
    _stage_ready_rebuild,
)


class UnavailableWake:
    """A stopped process cannot accept a wake; the published Job must survive."""

    def __init__(self):
        self.jobs = []

    def submit_wake(self, *, job_id):
        self.jobs.append(job_id)
        return MemoryRevectorizationWakeSubmissionResult(
            MemoryRevectorizationWakeSubmissionState.UNAVAILABLE
        )


class SelectedMemoryWorkflow:
    _client = http.HttpMemoryRevectorizationTests._client
    _confirm_active = runner_tests.MemoryRevectorizationRunnerTests._confirm_active
    _promote_source_to_target = (
        runner_tests.MemoryRevectorizationRunnerTests._promote_source_to_target
    )

    def setup_workflow(self, setup):
        setup(self)
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        self.fixture = _build_fixture(
            Path(self.temp.name) / "memory-provider",
            app_home=self.home,
            storage_provider=self.provider,
        )
        self.addCleanup(lambda: asyncio.run(self.fixture.mounted_runtime.stop()))
        _insert_active_generation(self.fixture)
        self.wake = UnavailableWake()

    @contextmanager
    def target(self):
        def binding(**kwargs):
            # This fixture has no production connection type. Keep that identity
            # synthetic while exercising real model-option lookup and selected history.
            self.assertIsNotNone(kwargs["storage_provider"])
            return replace(
                resolve_model_embedding_operation_binding(**kwargs),
                provider_class="local_runtime",
                data_egress_class="local_process",
                connection_type_id=CONNECTION_TYPE_ID,
            )

        with ExitStack() as stack:
            for module in (start, reacquisition, checkpoints):
                stack.enter_context(
                    patch.object(
                        module,
                        "_inspect_memory_revectorization_target_eligibility",
                        return_value=self.fixture.eligibility,
                    )
                )
                stack.enter_context(
                    patch.object(
                        module,
                        "resolve_model_embedding_operation_binding",
                        side_effect=binding,
                    )
                )
            yield

    def endpoint(self):
        return AppMemoryRevectorizationEndpoint(
            storage_provider=self.reopen(),
            app_home=self.home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            wake_worker=self.wake,
        )

    def queue_http(self):
        body = {
            "memory_provider_id": MEMORY_PROVIDER_ID,
            "memory_scope_id": MEMORY_SCOPE_ID,
            "expected_settings_revision": self.fixture.settings_revision,
        }
        with self._client(self.endpoint()) as client, self.target():
            preview = client.post(http.PATH + "/preview", headers=http.AUTHORIZATION, json=body)
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()["result_state"], "ready", preview.text)
            body["approved_rebuild_digest"] = preview.json()["approval_digest"]
            response = client.post(
                http.PATH, headers=http.AUTHORIZATION | http.IDEMPOTENCY, json=body
            )
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()["result_state"], "queued", response.text)
            job_id = response.json()["job_id"]
        self.assertEqual(self.wake.jobs, [job_id])
        return job_id

    def remount(self, handler):
        asyncio.run(self.fixture.mounted_runtime.stop())
        mounted = load_and_mount_plugin_runtime(
            storage_provider=self.reopen(),
            home=self.home,
            plugin_source_roots=(self.fixture.source_root,),
        )
        self.fixture = replace(
            self.fixture, runtime=mounted.loading_result, mounted_runtime=mounted
        )
        _install_handler(self.fixture, handler)
        return _MemoryRevectorizationDriver(
            app_home=self.home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=mounted,
        )

    def work(self):
        return read_background_work(self.home, storage_provider=self.reopen())

    def assert_terminal(self, job_id, state):
        with self._client(self.endpoint()) as client:
            status = client.get(http.PATH + "/" + job_id, headers=http.AUTHORIZATION)
            self.assertEqual(status.status_code, 200, status.text)
            self.assertEqual(status.json()["job_state"], state)
            self.assertEqual(status.json()["authorization_state"], "invalidated")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events_by_type(event_types=(JOB_STATE_CHANGED_EVENT_TYPE,))
            transitions = [
                e.payload["to_state"] for e in events if e.payload.get("job_id") == job_id
            ]
            self.assertEqual(session.memory_authorizations.list_live(limit=64), ())
        self.assertEqual(transitions, ["running", state])
        self.assertEqual(self.work().items, ())

    def test_lost_http_wake_recovers_private_promotion_and_publishes_terminal_history(self):
        job_id = self.queue_http()
        _stage_ready_rebuild(self.fixture, job_id)
        page = self.work()
        self.assertEqual(page.total_count, 1)
        self.assertEqual(page.items[0].job_id, job_id)
        self.assertEqual(page.items[0].kind, "memory_revectorization")
        phases = []

        def handler(request, context):
            phases.append(context.phase)
            self.assertEqual(request.payload, {"schema_version": 1})
            if context.phase == "build":
                context.promote(lambda database: self._promote_source_to_target(database, context))
                return {"schema_version": 1, "outcome": "activated"}
            if context.phase == "promotion_reconciliation":

                def confirm(database):
                    generation = database.snapshot().generation
                    self._confirm_active(context, target=True, pin=generation.generation_pin)
                    database.confirm_promoted()

                context.confirm_promoted(confirm)
                return {"schema_version": 1, "outcome": "already_active"}
            raise AssertionError("unexpected phase")

        driver = self.remount(handler)
        with self.target():
            recovered = driver.recover_startup()
        self.assertEqual(recovered.candidate_count, 1)
        self.assertEqual(recovered.terminal_count, 1)
        self.assertEqual(phases, ["build", "promotion_reconciliation"])
        self.assert_terminal(job_id, "completed")
        self.assertEqual(driver.recover_startup().candidate_count, 0)
        self.assertEqual(phases, ["build", "promotion_reconciliation"])

    def test_http_cancel_survives_restart_without_building_or_replaying(self):
        job_id = self.queue_http()
        with self._client(self.endpoint()) as client:
            arguments = dict(headers=http.AUTHORIZATION | {"Idempotency-Key": "cancel"})
            response = client.post(http.PATH + "/" + job_id + "/cancel", **arguments)
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()["result_state"], "cancel_requested")
            replay = client.post(http.PATH + "/" + job_id + "/cancel", **arguments)
            self.assertEqual(replay.json()["result_state"], "duplicate_completed")
        self.assertEqual(self.work().items[0].owner_state, "cancel_requested")
        phases = []

        def handler(_request, context):
            phases.append(context.phase)
            context.complete_abandonment(
                lambda _database: self._confirm_active(context, target=False)
            )
            return {"schema_version": 1, "outcome": "cancelled"}

        driver = self.remount(handler)
        with self.target():
            recovered = driver.recover_startup()
        self.assertEqual(recovered.terminal_count, 1)
        self.assertEqual(phases, ["cancel_reconciliation"])
        self.assert_terminal(job_id, "cancelled")
        self.assertEqual(driver.recover_startup().candidate_count, 0)
        self.assertEqual(phases, ["cancel_reconciliation"])


class SQLiteMemoryWorkflowTests(SelectedMemoryWorkflow, unittest.TestCase):
    def setUp(self):
        self.setup_workflow(storage.SQLiteRuntimeStorageTests.setUp)

    reopen = storage.SQLiteRuntimeStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLMemoryWorkflowTests(SelectedMemoryWorkflow, unittest.TestCase):
    def setUp(self):
        self.setup_workflow(storage.PostgreSQLRuntimeStorageTests.setUp)

    reopen = storage.PostgreSQLRuntimeStorageTests.reopen
