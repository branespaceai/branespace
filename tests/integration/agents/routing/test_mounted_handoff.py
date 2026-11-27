"""Disposable real router/classifier through HTTP to ordinary canonical turn acceptance."""

import os
import sqlite3
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Event, Thread
from unittest.mock import create_autospec, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.application.local_storage import compose_agent_session_service
from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.server.features.agents.agent_sessions.routing import AppRoutingSessionEndpoint
from branespace.app.services.agents.routing import invocation
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.routing.runtime_fixture import ROUTER_AVAILABLE, RuntimeFixture
from tests.integration.agents.sessions.http_session_fixtures import route_services
from tests.integration.substrate.persistence import test_runtime_storage as runtime_native


class MountedRoutingHandoffContract:
    def test_real_mounted_route_http_acceptance_and_duplicate_do_not_classify_twice(self):
        self.exercise_route(scheduled=False)

    def test_scheduled_mounted_route_links_one_occurrence_and_turn(self):
        self.exercise_route(scheduled=True)

    def exercise_route(self, *, scheduled):
        with self.provider.session() as storage, storage.transaction() as scope:
            initialize_local_identity_in_session(storage, scope=scope)
        fixture = RuntimeFixture(storage_provider=self.provider)
        self.addCleanup(fixture.close)
        profile = fixture.create_profile()
        service = compose_agent_session_service(
            fixture.home,
            (fixture.root,),
            fixture.storage_provider,
            full_personal=False,
            native_statistics=None,
        )
        scope = f"app_home:{fixture.home}"
        session = service.create_session(
            command_origin="local.http", authority_scope=scope, idempotency_key="new-session"
        ).session.session_id
        endpoint = AppAgentSessionEndpoint(service=service, worker=None)
        tools = create_autospec(AppFunctionToolWebEndpoint, instance=True)
        tools.require_surface.side_effect = lambda **surface: surface
        routing = AppRoutingSessionEndpoint(
            app_home=fixture.home,
            plugin_source_roots=(fixture.root,),
            mounted_runtime=fixture.mounted,
            session_endpoint=endpoint,
            function_tool_endpoint=tools,
            execution=service._execution,
        )
        self.addCleanup(routing.close)
        destination = patch(
            "branespace.app.server.features.agents.agent_sessions.routing.require_routed_destination_authority",
            return_value=None,
        )
        destination.start()
        self.addCleanup(destination.stop)
        services = replace(route_services(endpoint), routing_submission_endpoint=routing)
        with TestClient(create_asgi_app(services=services)) as client:
            headers = {
                "Authorization": "Bearer local-secret",
                "Origin": "http://127.0.0.1:5173",
                "Branespace-Presenter-Session-Id": "00000000-0000-4000-8000-000000000148",
                "Idempotency-Key": "one-routing-submission",
            }
            path = f"/api/v1/agent-sessions/{session}/routing-turns"
            body = {
                "router_profile_id": profile.profile_id,
                "expected_revision": profile.revision,
                "goal": [{"type": "text", "text": "Please act on this request."}],
                "computer_allowance": 1,
                "delegation_lifetime_seconds": 60,
            }
            if scheduled:
                from branespace.app.services.agents.scheduling.service import ScheduledTasks
                from tests.integration.agents.pending_inputs.test_scheduled_tasks import Calendar

                now = datetime(2026, 10, 4, 9, tzinfo=UTC)
                schedules = ScheduledTasks(
                    fixture.home, Calendar(), execution=service._execution, clock=lambda: now
                )
                schedules.save(
                    schedule_id=str(uuid4()),
                    expected_revision=0,
                    active=True,
                    definition=dict(
                        title="Scheduled routing proof",
                        provider_id="calendar.fixture",
                        rule=dict(
                            frequency="hourly",
                            timezone="UTC",
                            hour=9,
                            minute=0,
                            weekday=0,
                            monthday=1,
                            once_at="",
                        ),
                        conversation_mode="new",
                        family="routing",
                        submission=body,
                    ),
                )
                now += timedelta(hours=1)
                (occurrence,) = schedules.claim_due()
                occurrence = schedules.bind_session(occurrence, session)
                headers["Idempotency-Key"] = "scheduled-" + occurrence.occurrence_id
            accepted = client.post(path, headers=headers, json=body)
            if scheduled:
                self.assertEqual(422, accepted.status_code, accepted.text)
                surface = dict(
                    authority_scope=scope,
                    shell_origin=headers["Origin"],
                    presenter_session_id=headers["Branespace-Presenter-Session-Id"],
                )
                command = dict(body)
                command["text_blocks"] = tuple(block["text"] for block in command.pop("goal"))
                routing.submit(
                    session_id=session,
                    idempotency_key=headers["Idempotency-Key"],
                    **command,
                    **surface,
                )
            else:
                self.assertEqual(202, accepted.status_code, accepted.text)
            with routing._lock:
                owners = tuple(routing._owners.values())
            for _, thread, _ in owners:
                thread.join(10)
                self.assertFalse(thread.is_alive())
            if scheduled:
                final = routing.read_submission(
                    session_id=session, idempotency_key=headers["Idempotency-Key"], **surface
                )
                replay = routing.submit(
                    session_id=session,
                    idempotency_key=headers["Idempotency-Key"],
                    **command,
                    **surface,
                )
                self.assertEqual("submitted", final["state"], final)
                self.assertEqual(final["submission"], replay["submission"])
            else:
                final = client.get(path + "/submission", headers=headers)
                self.assertEqual(200, final.status_code, final.text)
                self.assertEqual("submitted", final.json()["state"], final.text)
                self.assertEqual("act", final.json()["selected_target"]["alias"])
                replay = client.post(path, headers=headers, json=body)
                self.assertEqual(202, replay.status_code, replay.text)
                self.assertEqual(final.json()["submission"], replay.json()["submission"])
            self.assertEqual(1, len(fixture.model_calls()))
            turns = service.get_session(session_id=session).turns
            self.assertEqual(1, len(turns))
            if scheduled:
                with schedules.transaction() as store:
                    recorded = store.occurrence(occurrence.occurrence_id)
                    self.assertEqual(
                        (recorded.state, recorded.turn_id), ("running", turns[0].turn_id)
                    )


@unittest.skipUnless(ROUTER_AVAILABLE, "standalone routing plugin required")
class MountedRoutingHandoffTests(MountedRoutingHandoffContract, unittest.TestCase):
    setUp = runtime_native.SQLiteRuntimeStorageTests.setUp
    reopen = runtime_native.SQLiteRuntimeStorageTests.reopen

    def test_unrelated_pending_commit_does_not_block_routing_context_snapshot(self):
        from branespace.app.services.agents.routing import storage as route_storage
        from branespace.app.services.agents.routing.inspection import inspect_router_binding
        from branespace.app.services.agents.routing.submission_context import routing_context
        from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt
        from branespace.kernel.domain.substrate.objects import ObjectId

        fixture = RuntimeFixture(storage_provider=self.provider)
        self.addCleanup(fixture.close)
        profile = fixture.create_profile()
        service = compose_agent_session_service(
            fixture.home,
            (fixture.root,),
            self.provider,
            full_personal=False,
            native_statistics=None,
        )
        session_id = service.create_session(
            command_origin="local.http",
            authority_scope=f"app_home:{fixture.home}",
            idempotency_key="snapshot-routing-session",
        ).session.session_id
        record = RoutingAttempt(
            attempt_id=str(uuid4()),
            session_id=session_id,
            router_profile_id=profile.profile_id,
            router_profile_revision=profile.revision,
            request_key_digest="sha256:" + "a" * 64,
            request_digest="sha256:" + "b" * 64,
            submitted_content_object_id=ObjectId.from_bytes(b"synthetic").value,
        )
        with self.provider.session() as session, session.transaction() as scope:
            session.routing_attempts.reserve(record, scope=scope)
        binding = inspect_router_binding(
            fixture.home,
            profile.document.router_provider_id,
            plugin_source_roots=(fixture.root,),
            mounted_runtime=fixture.mounted,
            storage_provider=self.provider,
        )
        binding.require_runtime_current(fixture.home, (fixture.root,))
        pending, errors = Event(), []

        def writer():
            from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection

            try:
                with self.provider.session() as session:
                    native = native_sqlite_connection(session._connection)
                    native.set_trace_callback(
                        lambda sql: pending.set() if sql == "COMMIT" else None
                    )
                    try:
                        with session.transaction():
                            session.events.append(
                                event_type="test.unrelated",
                                source="test",
                                actor_id=None,
                                payload={},
                            )
                    finally:
                        native.set_trace_callback(None)
            except BaseException as error:
                errors.append(error)

        original = route_storage.personal_turn_session

        @contextmanager
        def held_snapshot(*args, **kwargs):
            thread = None
            try:
                with original(*args, **kwargs) as context:
                    thread = Thread(target=writer)
                    thread.start()
                    self.assertTrue(pending.wait(3))
                    # Confirm actual SQLite pending-writer contention, rather
                    # than relying on when the writer thread was scheduled.
                    deadline = time.monotonic() + 2
                    probe = sqlite3.connect(self.provider.path, timeout=0, autocommit=True)
                    try:
                        while True:
                            try:
                                probe.execute("SELECT COUNT(*) FROM events").fetchone()
                            except sqlite3.OperationalError as error:
                                self.assertIn("locked", str(error))
                                break
                            self.assertLess(
                                time.monotonic(), deadline, "writer did not reach pending commit"
                            )
                            time.sleep(0.005)
                    finally:
                        probe.close()
                    yield context
            finally:
                if thread is not None:
                    thread.join(5)
                    self.assertFalse(thread.is_alive())
                self.assertEqual(errors, [])

        with (
            patch.object(route_storage, "personal_turn_session", held_snapshot),
            patch.object(
                type(binding),
                "require_session_current",
                autospec=True,
                side_effect=type(binding).require_session_current,
            ) as check_binding,
            patch.object(
                binding.publication._state.reader,
                "read",
                side_effect=AssertionError("Runtime currentness must join the held snapshot."),
            ),
        ):
            source, alias = routing_context(
                home=fixture.home,
                execution=service._execution,
                record=record,
                profile=profile,
                binding=binding,
                generation_id=str(uuid4()),
            )
            self.assertEqual(source.messages, ())
            self.assertIsNotNone(source.context_owner)
            self.assertIsNone(alias)
            check_binding.assert_called_once()


@unittest.skipUnless(ROUTER_AVAILABLE, "standalone routing plugin required")
class MountedRoutingEntryAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = RuntimeFixture()
        self.addCleanup(self.fixture.close)
        self.fixture.create_profile()

    def test_busy_entry_read_admits_one_classifier_after_fresh_permission_check(self):
        from branespace.app.services.agents.routing import context
        from branespace.data_layer.common.transactions.connections import ConnectionOwner
        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

        fixture = self.fixture
        original = context.read_routing_context_current
        for revoke in (False, True):
            source = fixture.context_source(("Earlier forecast.",))
            reads = 0
            calls_before = len(fixture.model_calls())

            def read(*, revoke=revoke, **kwargs):
                nonlocal reads
                reads += 1
                if reads <= 2:
                    if reads == 2 and revoke:
                        fixture.revoke("classifier_model")
                    with patch.object(
                        ConnectionOwner, "_reserve", side_effect=TransactionAdmissionBusy
                    ):
                        return original(**kwargs)
                return original(**kwargs)

            with (
                self.subTest(revoke=revoke),
                patch.object(context, "read_routing_context_current", read),
            ):
                result = fixture.invoke(
                    context_source=source, _binding=source.context_owner.binding
                )
                self.assertGreaterEqual(reads, 3)
                self.assertEqual(result.state, "failed" if revoke else "selected", result)
                self.assertEqual(len(fixture.model_calls()) - calls_before, 0 if revoke else 1)

    def test_cancellation_and_deadline_during_entry_contention_do_not_start_a_classifier(self):
        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

        fixture = self.fixture
        for cancel in (True, False):
            cancellation = Event()
            with (
                self.subTest(cancel=cancel),
                patch.object(invocation, "monotonic_ns", return_value=1) as clock,
            ):

                def busy(cancel=cancel, cancellation=cancellation):
                    if cancel:
                        cancellation.set()
                    clock.return_value = 2
                    raise TransactionAdmissionBusy()

                with patch.object(
                    invocation._RoutingContext, "require_current", side_effect=busy
                ) as read:
                    result = fixture.invoke(cancellation=cancellation, deadline_ns=2)
                self.assertEqual(
                    (result.state, result.reason_code),
                    (
                        ("cancelled", "routing_cancelled")
                        if cancel
                        else ("failed", "routing_storage_busy")
                    ),
                )
                read.assert_called_once()
                self.assertIsNone(result.classifier_invocation_id)
                self.assertEqual(fixture.model_calls(), [])

    def test_unconfirmed_permission_read_is_not_retried_as_contention(self):
        from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        fixture = self.fixture
        error = ScopedPermissionGrantReadError()
        error.__cause__ = TransactionOutcomeUnknownError()
        with patch.object(invocation._RoutingContext, "require_current", side_effect=error) as read:
            result = fixture.invoke()
        read.assert_called_once()
        self.assertEqual((result.state, result.reason_code), ("failed", "routing_unavailable"))
        self.assertEqual(fixture.model_calls(), [])

    def test_storage_refusal_after_model_entry_never_repeats_the_route(self):
        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

        fixture = self.fixture
        original = invocation._RoutingContext.require_current
        refused = []

        def current(context, *args, **kwargs):
            if context.phase == "settled":
                refused.append(context.child_id)
                raise TransactionAdmissionBusy()
            return original(context, *args, **kwargs)

        with patch.object(invocation._RoutingContext, "require_current", current):
            result = fixture.invoke()
        self.assertEqual(result.state, "failed", result)
        self.assertNotEqual(result.reason_code, "routing_storage_busy")
        self.assertEqual(refused, [result.classifier_invocation_id])
        self.assertEqual(len(fixture.model_calls()), 1)


@unittest.skipUnless(
    ROUTER_AVAILABLE and os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"),
    "disposable PostgreSQL and routing plugin required",
)
class PostgreSQLMountedRoutingHandoffTests(MountedRoutingHandoffContract, unittest.TestCase):
    setUp = runtime_native.PostgreSQLRuntimeStorageTests.setUp
    reopen = runtime_native.PostgreSQLRuntimeStorageTests.reopen
