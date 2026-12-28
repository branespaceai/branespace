"""One selected owner serves concurrent turns, indexing, retrieval and scheduling."""

import asyncio
import json
import sqlite3
import unittest
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event, Lock
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from httpx import ASGITransport, AsyncClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.composition_presets import create_agent_run_composition_preset
from branespace.app.services.agents.scheduling.service import ScheduledTasks
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.lifecycle.refresh import (
    OAuthTokenHttpTransport,
)
from branespace.app.services.governance.capabilities.invocations import membrane
from branespace.data_layer.common.transactions.connections import ConnectionOwner
from tests.integration.agents.pending_inputs import test_scheduled_tasks as scheduling
from tests.integration.agents.session_execution import test_concurrent_worker as concurrent
from tests.integration.agents.sessions.http_session_fixtures import route_app
from tests.integration.extensions.authorization.lifecycle import test_selected_refresh as refresh
from tests.integration.relevance.runtime import test_selected_retrieval as retrieval
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    CORE_PLUGIN_SOURCE_ROOT,
    PRESET_ID,
    _SuccessfulAgentRunCommand,
)


class MixedStorageWorkloadTests(unittest.TestCase):
    worker = concurrent.ConcurrentSessionWorkerTests.worker
    body = concurrent.ConcurrentSessionWorkerTests.body
    submit = concurrent.ConcurrentSessionWorkerTests.submit
    wait_started = concurrent.ConcurrentSessionWorkerTests.wait_started
    states = concurrent.ConcurrentSessionWorkerTests.states
    wait_states = concurrent.ConcurrentSessionWorkerTests.wait_states

    def test_shared_owner_serves_work_while_four_model_calls_wait(self):
        relevance = retrieval.SQLiteSelectedRetrievalTests("runTest")
        owners, dispatches, transports, opened = set(), [], set(), set()
        peak_owned = 0
        lock = Lock()
        original_lease = ConnectionOwner.lease
        original_before_handler = membrane._pre_handler_revalidation_result

        @contextmanager
        def lease(owner, *args, **kwargs):
            nonlocal peak_owned
            with lock:
                owners.add(owner)
            with original_lease(owner, *args, **kwargs) as borrowed:
                owned = owner.state().owned
                with lock:
                    transports.add(borrowed.connection)
                    peak_owned = max(peak_owned, owned)
                yield borrowed

        def effect_boundary(name):
            # Other workers may be using the same owner. Only this effect's
            # execution context must be clear of borrowed database resources.
            with lock:
                self.assertTrue(owners)
                self.assertTrue(all(owner._context.get() is None for owner in owners))
                dispatches.append(name)

        def before_handler(**kwargs):
            result = original_before_handler(**kwargs)
            if result is None:
                effect_boundary(kwargs["request_envelope"].capability_name)
            return result

        def observe_effect(name, method):
            def invoke(participant, *args, **kwargs):
                effect_boundary(name)
                return method(participant, *args, **kwargs)

            return invoke

        self._model_boundary = lambda: effect_boundary("controlled_model_wait")

        with (
            patch.object(ConnectionOwner, "lease", lease),
            patch.object(membrane, "_pre_handler_revalidation_result", before_handler),
            patch.object(
                OAuthTokenHttpTransport,
                "post_once",
                observe_effect("oauth_http", OAuthTokenHttpTransport.post_once),
            ),
            patch.object(
                OAuthCredentialVault,
                "read_candidate",
                observe_effect("oauth_vault_read", OAuthCredentialVault.read_candidate),
            ),
            patch.object(
                OAuthCredentialVault,
                "write_candidate",
                observe_effect("oauth_vault_write", OAuthCredentialVault.write_candidate),
            ),
        ):
            try:
                relevance.setUp()
                self._prepare_sessions(relevance)
                oauth = self._prepare_oauth(relevance)
                # The standalone vector fixture seeds only source facts.
                # A combined worker scenario needs full canonical turns so
                # recovery can validate every accepted conversation turn.
                relevance.message = self._canonical_message
                relevance.prepare()
                target_conversation = relevance.conversation()
                target, _ = relevance.message(
                    target_conversation, text="Synthetic related private retrieval material"
                )
                scheduler = self._prepare_schedule()
                # Both installed plugin families now use the final activated
                # release inventory and the same already-selected Core owner.
                oauth.roots = (*oauth.roots, relevance.catalog)
                oauth.remount()
                # Two ordinary roots and a relief reader, one nested lease each,
                # plus one confirmation. Check outside leases so a breach cannot
                # be translated into a provider error.
                self.assertLessEqual(peak_owned, 7)
                peak_owned = 0
                owners.clear()
                transports.clear()
                dispatches.clear()
                native_connect = sqlite3.connect

                def connect(*args, **kwargs):
                    # Any physical SQLite open in this workload must originate
                    # inside its one selected owner's current lease. This also
                    # catches accidentally constructed independent providers.
                    with lock:
                        self.assertTrue(any(owner._context.get() is not None for owner in owners))
                    connection = native_connect(*args, **kwargs)
                    with lock:
                        opened.add(connection)
                    return connection

                started = monotonic()
                with (
                    patch.object(sqlite3, "connect", connect),
                    patch.object(sqlite3.dbapi2, "connect", connect),
                ):
                    asyncio.run(self._exercise(relevance, target, scheduler, oauth))
                elapsed = monotonic() - started
                owner = self.service._execution.provider.connection_owner._owner
                self.assertEqual(owners, {owner})
                self.assertLessEqual(opened, transports)
                state = owner.state()
                self.assertEqual(
                    (state.active, state.root_waiters, state.confirmation_waiters), (0, 0, 0)
                )
                self.assertEqual(state.failed_closures + state.cleanup_failures, 0)
                self.assertIn("model.embed", dispatches)
                self.assertIn("relevance.query", dispatches)
                self.assertEqual(dispatches.count("controlled_model_wait"), 4)
                self.assertEqual(dispatches.count("oauth_http"), 1)
                self.assertIn("oauth_vault_read", dispatches)
                self.assertIn("oauth_vault_write", dispatches)
            finally:
                if hasattr(self, "service"):
                    self.service.close()
                self.assertTrue(relevance.doCleanups())
        self.assertLessEqual(peak_owned, 7)
        self.assertTrue(owner.state().closed)
        self.assertEqual(owner.state().owned, 0)
        for connection in transports:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
        print(
            "mixed_storage_workload="
            + json.dumps(
                {
                    "elapsed_seconds": elapsed,
                    "physical_connections_used": len(transports),
                    "physical_connections_peak": peak_owned,
                    "selected_owners": len(owners),
                    "controlled_model_waits": dispatches.count("controlled_model_wait"),
                    "effect_boundaries_checked": len(dispatches),
                },
                sort_keys=True,
            )
        )

    def _prepare_sessions(self, relevance):
        created = create_agent_run_composition_preset(
            home=relevance.home,
            display_name="Concurrent mixed workload",
            agent_provider_id="ai.example.agent.default",
            agent_provider_plugin_id="ai.example.agent",
            model_provider_id="ai.example.model.default",
            model_provider_plugin_id="ai.example.model",
            model_id="example-model",
            command_origin="local.cli",
            actor_id="local.node.operator",
            preset_id_factory=lambda: PRESET_ID,
            storage_provider=relevance.storage,
        )
        self.preset_id, self.revision = created.preset.preset_id, created.preset.revision
        self.service = AgentSessionService(
            app_home=relevance.home,
            plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            storage_provider=relevance.storage,
        )
        self.app = route_app(AppAgentSessionEndpoint(service=self.service, worker=None))

    def _prepare_schedule(self):
        now = [datetime(2026, 10, 4, 9, tzinfo=UTC)]
        scheduler = ScheduledTasks(
            self.service.app_home,
            scheduling.Calendar(),
            execution=self.service._execution,
            clock=lambda: now[0],
        )
        fixture = SimpleNamespace(
            service=scheduler,
            schedule=str(uuid4()),
            profile=self.preset_id,
            revision=self.revision,
            now=now[0],
        )
        scheduling.ScheduledTaskTests.save(fixture, once=True)
        now[0] += timedelta(hours=1)
        return scheduler

    def _prepare_oauth(self, relevance):
        oauth = refresh.SQLiteSelectedRefreshTests("runTest")
        relevance.addCleanup(oauth.doCleanups)
        oauth.home, oauth.provider = relevance.home, relevance.storage
        oauth.reopen = lambda: relevance.storage
        oauth.arrange()
        oauth.previous, oauth.vault = oauth.enterContext(oauth.initial())
        return oauth

    def _canonical_message(self, conversation, *, text):
        submitted = self.service.submit_turn(
            session_id=conversation,
            preset_id=self.preset_id,
            preset_revision=self.revision,
            model_id=None,
            text_blocks=(text,),
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key=f"seed-{uuid4()}",
        ).turn
        self.command = _SuccessfulAgentRunCommand(
            app_home=self.service.app_home, storage_provider=self.service._execution.provider
        )

        async def complete():
            worker = self.worker()
            await worker.start()
            try:
                async with asyncio.timeout(5):
                    while (
                        str(
                            self.service.get_turn(
                                session_id=conversation, turn_id=submitted.turn_id
                            ).state
                        )
                        != "completed"
                    ):
                        await asyncio.sleep(0.01)
            finally:
                await worker.stop()

        asyncio.run(complete())
        with (
            self.service._execution.provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            source = session.relevance_messages.get(submitted.submitted_message_id)
            return source.message_id, source.content_object_id

    async def _exercise(self, relevance, target, scheduler, oauth):
        # Canonical Run transitions are real; only the external model response
        # is controlled, as in the existing session-worker concurrency fixture.
        self.command = concurrent._ControlledModelCalls(
            relevance.home,
            storage_provider=relevance.storage,
            before_wait=lambda: self._model_boundary(),
        )
        async with AsyncClient(transport=ASGITransport(self.app), base_url="http://test") as client:
            turns = [await self.submit(client, index) for index in range(4)]
            worker = self.worker()
            await worker.start()
            try:
                for index in range(4):
                    await self.wait_started(index)
                self.assertEqual(self.command.peak, 4)
                barrier = Barrier(6)
                writers_done = Event()

                def claim():
                    barrier.wait(3)
                    return scheduler.claim_due()

                def index_and_query():
                    barrier.wait(3)
                    authorization = relevance.authorize()
                    service = relevance.composition.maintenance_runtime.service
                    result = service.reconcile()
                    self.assertEqual((result.created, result.unavailable), (1, 0), result)
                    relevance.finish(service, authorization, writers_done=writers_done)
                    relevance.bind_client()
                    relevance.authorize_query()
                    response = relevance.query()
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertIn(target, response.text)

                def refresh_oauth():
                    barrier.wait(3)
                    with oauth.network(
                        (
                            dict(
                                access_token="synthetic-mixed-refreshed-access",
                                token_type="Bearer",
                                expires_in=3600,
                            ),
                        )
                    ):
                        current = oauth.refresh(oauth.previous, oauth.vault, oauth.provider)
                    self.assertEqual(current.lifecycle.state, "ready")
                    self.assertEqual(current.binding, oauth.previous.binding)
                    self.assertEqual(current.pointer_revision, oauth.previous.pointer_revision + 1)
                    self.assertEqual(oauth.latest_operation(current).state.outcome, "succeeded")
                    self.assertIsNone(current.lease.operation_id)
                    oauth.assert_durable_current(current)
                    self.assertEqual(len(oauth.sockets), 1)

                # Drain every thread before releasing the model waits, even on failure.
                indexing = asyncio.create_task(asyncio.to_thread(index_and_query))
                writers = await asyncio.gather(
                    asyncio.to_thread(refresh_oauth),
                    *(asyncio.to_thread(claim) for _ in range(4)),
                    return_exceptions=True,
                )
                writers_done.set()
                (indexed,) = await asyncio.gather(indexing, return_exceptions=True)
                for result in (*writers, indexed):
                    if isinstance(result, BaseException):
                        raise result
                self.assertEqual(sum(len(claims) for claims in writers[1:]), 1)
                snapshot = scheduler.snapshot()
                self.assertEqual(len(snapshot), 1)
                self.assertEqual(len(snapshot[0]["occurrences"]), 1)
                self.assertEqual(snapshot[0]["occurrences"][0]["state"], "claimed")
                self.assertEqual(await self.states(client, turns), ["running"] * 4)
                self.command.release_all()
                await self.wait_states(client, turns, ["completed"] * 4)
            finally:
                self.command.release_all()
                await worker.stop()
