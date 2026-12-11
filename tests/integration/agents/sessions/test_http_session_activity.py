from __future__ import annotations

import asyncio
import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from branespace.app.runtime.storage.selection import (
    conversation_storage_scope,
    initialize_selected_core,
)
from branespace.app.server.features.agents.agent_sessions import (
    AgentSessionWorker,
    AppAgentSessionEndpoint,
)
from branespace.app.services.agents.sessions import (
    AgentSessionActivityHub,
    AgentSessionService,
    read_agent_session_corpus_revision,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    new_worker_generation_id,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_ENABLED_EVENT_TYPE,
    PLUGIN_INSTALLED_EVENT_TYPE,
    PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.feedback import (
    CONTEXT_USEFULNESS,
    FeedbackCommand,
    FeedbackReference,
)
from branespace.kernel.services.feedback import FeedbackService
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionEndpointUnavailable,
)
from branespace.surfaces.http.features.agents.agent_sessions.routes import (
    _projection_with_latest_turn,
    _session_stream,
    wait_for_agent_session_corpus_revision,
)
from tests.integration.agents.sessions.http_session_fixtures import (
    AUTHORIZATION,
    PATH,
    _CorpusRevisionDisconnectRequest,
    _CorpusRevisionEndpoint,
    _DisconnectAfterChecksRequest,
    _DisconnectAfterSnapshotRequest,
    _NeverDisconnectedRequest,
    _Verifier,
    append_test_event,
    route_app,
    route_services,
)
from tests.support.agents.runs.session_service import (
    _BlockingSuccessfulAgentRunCommand,
    configured_service,
)


@contextmanager
def _temporary_configured_service():
    with tempfile.TemporaryDirectory() as tmpdir:
        service, preset_id, preset_revision = configured_service(Path(tmpdir))
        try:
            yield service, preset_id, preset_revision
        finally:
            service.close()


class HttpDurableAgentSessionTests(unittest.TestCase):
    def test_browser_projection_can_disconnect_while_core_finishes_and_a_fresh_client_reopens(
        self,
    ) -> None:
        with _temporary_configured_service() as (service, preset_id, preset_revision):
            command = _BlockingSuccessfulAgentRunCommand(
                app_home=service.app_home,
            )
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope="test:agent-sessions",
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )
            app = route_app(AppAgentSessionEndpoint(service=service, worker=None))

            async def exercise() -> tuple[str, str, dict[str, object]]:
                await worker.start()
                try:
                    with closing(TestClient(app)) as first_client:
                        created = first_client.post(
                            PATH,
                            headers={
                                **AUTHORIZATION,
                                "Idempotency-Key": "disconnect-create",
                            },
                            json={},
                        )
                        session_id = created.json()["session"]["session_id"]
                        submitted = first_client.post(
                            f"{PATH}/{session_id}/turns",
                            headers={
                                **AUTHORIZATION,
                                "Idempotency-Key": "disconnect-submit",
                            },
                            json={
                                "preset_id": preset_id,
                                "preset_revision": preset_revision,
                                "model_id": None,
                                "goal": [
                                    {
                                        "type": "text",
                                        "text": "Finish after this browser is gone.",
                                    }
                                ],
                            },
                        )
                        turn_id = submitted.json()["turn"]["turn_id"]

                    started = await asyncio.to_thread(command.started.wait, 1.0)
                    self.assertTrue(started, "Core did not dispatch the accepted turn")
                    command.release.set()
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=session_id,
                            turn_id=turn_id,
                        )
                        if current.state == "completed":
                            break
                        await asyncio.sleep(0.01)
                    else:
                        self.fail(
                            f"Core did not finish after the first client disconnected: {current!r}"
                        )

                    with closing(TestClient(app)) as reopened_client:
                        reopened = reopened_client.get(
                            f"{PATH}/{session_id}",
                            headers=AUTHORIZATION,
                        )
                    return session_id, turn_id, reopened.json()
                finally:
                    command.release.set()
                    await worker.stop()

            # Browser lifetimes do not stop the server's admission owner.
            with TestClient(app):
                session_id, turn_id, reopened = asyncio.run(exercise())

        self.assertEqual(reopened["session"]["session_id"], session_id)
        self.assertEqual(reopened["session"]["active_turn_id"], None)
        self.assertEqual(reopened["turns"][0]["turn_id"], turn_id)
        self.assertEqual(reopened["turns"][0]["state"], "completed")
        self.assertEqual(
            reopened["turns"][0]["output_text_blocks"],
            ["durable model output"],
        )

    def test_lifecycle_snapshot_includes_the_latest_turn_beyond_its_bounded_first_page(
        self,
    ) -> None:
        with _temporary_configured_service() as (service, preset_id, preset_revision):
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            created = endpoint.create(
                authority_scope="test:agent-sessions",
                idempotency_key="stream-page-create",
            )
            turn_ids: list[str] = []
            for index in range(3):
                submitted = endpoint.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=(f"Bounded message {index}",),
                    authority_scope="test:agent-sessions",
                    idempotency_key=f"stream-page-submit-{index}",
                )
                turn_ids.append(submitted.turn.turn_id)
                endpoint.cancel_turn(
                    session_id=created.session.session_id,
                    turn_id=submitted.turn.turn_id,
                    authority_scope="test:agent-sessions",
                    idempotency_key=f"stream-page-cancel-{index}",
                )
            first_page = endpoint.get(
                session_id=created.session.session_id,
                limit=1,
                after_sequence=None,
            )
            projected = asyncio.run(
                _projection_with_latest_turn(
                    endpoint=endpoint,
                    projection=first_page,
                )
            )

        self.assertTrue(first_page.has_more)
        self.assertEqual(
            [turn.turn_id for turn in projected.turns],
            [turn_ids[0], turn_ids[-1]],
        )

    def test_metadata_cancellation_and_lifecycle_stream_share_the_same_projection(self) -> None:
        with _temporary_configured_service() as (service, preset_id, preset_revision):
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            client = TestClient(route_app(endpoint))
            created = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "http-metadata-create"},
                json={},
            )
            session_id = created.json()["session"]["session_id"]
            renamed = client.patch(
                f"{PATH}/{session_id}",
                headers={**AUTHORIZATION, "Idempotency-Key": "http-metadata-rename"},
                json={"title": "Durable HTTP session"},
            )
            submitted = client.post(
                f"{PATH}/{session_id}/turns",
                headers={**AUTHORIZATION, "Idempotency-Key": "http-cancel-submit"},
                json={
                    "preset_id": preset_id,
                    "preset_revision": preset_revision,
                    "model_id": None,
                    "goal": [{"type": "text", "text": "Do not dispatch this turn."}],
                },
            )
            turn_id = submitted.json()["turn"]["turn_id"]
            cancelled = client.post(
                f"{PATH}/{session_id}/turns/{turn_id}/cancel",
                headers={**AUTHORIZATION, "Idempotency-Key": "http-cancel-command"},
            )
            archived = client.delete(
                f"{PATH}/{session_id}",
                headers={**AUTHORIZATION, "Idempotency-Key": "http-metadata-archive"},
            )
            hidden = client.get(PATH, headers=AUTHORIZATION)
            retained = client.get(f"{PATH}?include_archived=true", headers=AUTHORIZATION)

            initial = endpoint.get(session_id=session_id, limit=100, after_sequence=None)

            async def first_stream_item() -> bytes:
                stream = _session_stream(
                    request=_NeverDisconnectedRequest(),
                    endpoint=endpoint,
                    session_id=session_id,
                    limit=100,
                    initial=initial,
                )
                try:
                    return await anext(stream)
                finally:
                    await stream.aclose()

            streamed = asyncio.run(first_stream_item()).decode()

        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.assertEqual(renamed.json()["session"]["title"], "Durable HTTP session")
        self.assertEqual(cancelled.status_code, 202, cancelled.text)
        self.assertEqual(cancelled.json()["turn"]["state"], "cancelled")
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertTrue(archived.json()["session"]["archived"])
        self.assertEqual(hidden.json()["sessions"], [])
        self.assertEqual(retained.json()["sessions"][0]["session_id"], session_id)
        self.assertIn("event: session\n", streamed)
        self.assertIn(f'"session_id":"{session_id}"', streamed)
        self.assertIn('"state":"cancelled"', streamed)

    def test_lifecycle_stream_multiplexes_exact_sanitized_live_activity(self) -> None:
        with _temporary_configured_service() as (service, preset_id, preset_revision):
            activity_hub = AgentSessionActivityHub()
            endpoint = AppAgentSessionEndpoint(
                service=service,
                worker=None,
                activity_hub=activity_hub,
            )
            client = TestClient(route_app(endpoint))
            created = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "activity-create"},
                json={},
            )
            session_id = created.json()["session"]["session_id"]
            submitted = client.post(
                f"{PATH}/{session_id}/turns",
                headers={**AUTHORIZATION, "Idempotency-Key": "activity-submit"},
                json={
                    "preset_id": preset_id,
                    "preset_revision": preset_revision,
                    "model_id": None,
                    "goal": [{"type": "text", "text": "Stream the real response."}],
                },
            )
            turn_id = submitted.json()["turn"]["turn_id"]
            activity_hub.publish(
                session_id=session_id,
                turn_id=turn_id,
                kind="output_text_delta",
                source_class="model",
                payload={"text": "real provider delta"},
            )
            initial = endpoint.get(session_id=session_id, limit=100, after_sequence=None)

            async def first_two_stream_items() -> tuple[bytes, bytes]:
                stream = _session_stream(
                    request=_NeverDisconnectedRequest(),
                    endpoint=endpoint,
                    session_id=session_id,
                    limit=100,
                    initial=initial,
                )
                try:
                    return await anext(stream), await anext(stream)
                finally:
                    await stream.aclose()

            session_item, activity_item = asyncio.run(first_two_stream_items())

            async def reconnect_after_exact_cursor() -> tuple[bytes, bool]:
                stream = _session_stream(
                    request=_DisconnectAfterSnapshotRequest(),
                    endpoint=endpoint,
                    session_id=session_id,
                    limit=100,
                    initial=initial,
                    initial_activity_cursor={turn_id: 1},
                )
                try:
                    snapshot = await anext(stream)
                    try:
                        await anext(stream)
                    except StopAsyncIteration:
                        return snapshot, False
                    return snapshot, True
                finally:
                    await stream.aclose()

            reconnected_snapshot, replayed_activity = asyncio.run(reconnect_after_exact_cursor())

        self.assertIn(b"event: session\n", session_item)
        self.assertIn(b"event: activity\n", activity_item)
        self.assertIn(b'"kind":"output_text_delta"', activity_item)
        self.assertIn(b'"source_class":"model"', activity_item)
        self.assertIn(b'"timestamp":"', activity_item)
        self.assertIn(b'"text":"real provider delta"', activity_item)
        self.assertIn(b"event: session\n", reconnected_snapshot)
        self.assertFalse(replayed_activity)

    def test_lifecycle_stream_does_not_reread_the_durable_projection_at_activity_rate(
        self,
    ) -> None:
        with _temporary_configured_service() as (service, _, _):
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            created = endpoint.create(
                authority_scope="test:agent-sessions",
                idempotency_key="bounded-projection-stream-create",
            )
            session_id = created.session.session_id
            initial = endpoint.get(session_id=session_id, limit=100, after_sequence=None)

            async def consume_until_disconnect() -> tuple[bytes, int]:
                with patch.object(endpoint, "get", wraps=endpoint.get) as get:
                    stream = _session_stream(
                        request=_DisconnectAfterChecksRequest(5),
                        endpoint=endpoint,
                        session_id=session_id,
                        limit=100,
                        initial=initial,
                    )
                    try:
                        snapshot = await anext(stream)
                        with self.assertRaises(StopAsyncIteration):
                            await anext(stream)
                    finally:
                        await stream.aclose()
                    return snapshot, get.call_count

            snapshot, projection_reads = asyncio.run(consume_until_disconnect())

        self.assertIn(b"event: session\n", snapshot)
        self.assertEqual(projection_reads, 0)

    def test_idle_lifecycle_stream_flushes_retained_activity_then_closes(self) -> None:
        with _temporary_configured_service() as (service, preset_id, preset_revision):
            activity_hub = AgentSessionActivityHub()
            endpoint = AppAgentSessionEndpoint(
                service=service,
                worker=None,
                activity_hub=activity_hub,
            )
            created = endpoint.create(
                authority_scope="test:agent-sessions",
                idempotency_key="idle-stream-create",
            )
            session_id = created.session.session_id
            submitted = endpoint.submit_turn(
                session_id=session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Finish and close the live projection.",),
                authority_scope="test:agent-sessions",
                idempotency_key="idle-stream-submit",
            )
            activity_hub.publish(
                session_id=session_id,
                turn_id=submitted.turn.turn_id,
                kind="reasoning_summary",
                source_class="agent",
                payload={"summary": "Prepared the bounded response."},
            )
            endpoint.cancel_turn(
                session_id=session_id,
                turn_id=submitted.turn.turn_id,
                authority_scope="test:agent-sessions",
                idempotency_key="idle-stream-cancel",
            )
            initial = endpoint.get(session_id=session_id, limit=100, after_sequence=None)

            async def consume_to_close() -> tuple[bytes, ...]:
                stream = _session_stream(
                    request=_NeverDisconnectedRequest(),
                    endpoint=endpoint,
                    session_id=session_id,
                    limit=100,
                    initial=initial,
                )
                try:
                    return tuple([item async for item in stream])
                finally:
                    await stream.aclose()

            emitted = asyncio.run(consume_to_close())

        self.assertEqual(len(emitted), 2)
        self.assertIn(b"event: session\n", emitted[0])
        self.assertIn(b'"state":"cancelled"', emitted[0])
        self.assertIn(b"event: activity\n", emitted[1])
        self.assertIn(b'"kind":"reasoning_summary"', emitted[1])
        self.assertIn(b'"summary":"Prepared the bounded response."', emitted[1])

    def test_active_lifecycle_stream_closes_after_delivering_terminal_snapshot(
        self,
    ) -> None:
        with _temporary_configured_service() as (service, preset_id, preset_revision):
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            created = endpoint.create(
                authority_scope="test:agent-sessions",
                idempotency_key="active-stream-create",
            )
            session_id = created.session.session_id
            submitted = endpoint.submit_turn(
                session_id=session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Stay live until Core settles.",),
                authority_scope="test:agent-sessions",
                idempotency_key="active-stream-submit",
            )
            initial = endpoint.get(session_id=session_id, limit=100, after_sequence=None)

            async def consume_through_terminal() -> tuple[bytes, bytes]:
                stream = _session_stream(
                    request=_NeverDisconnectedRequest(),
                    endpoint=endpoint,
                    session_id=session_id,
                    limit=100,
                    initial=initial,
                )
                try:
                    active_snapshot = await anext(stream)
                    endpoint.cancel_turn(
                        session_id=session_id,
                        turn_id=submitted.turn.turn_id,
                        authority_scope="test:agent-sessions",
                        idempotency_key="active-stream-cancel",
                    )
                    terminal_snapshot = await asyncio.wait_for(anext(stream), timeout=2.0)
                    with self.assertRaises(StopAsyncIteration):
                        await asyncio.wait_for(anext(stream), timeout=1.0)
                    return active_snapshot, terminal_snapshot
                finally:
                    await stream.aclose()

            active_snapshot, terminal_snapshot = asyncio.run(consume_through_terminal())

        self.assertIn(b"event: session\n", active_snapshot)
        self.assertIn(b'"state":"queued"', active_snapshot)
        self.assertIn(b"event: session\n", terminal_snapshot)
        self.assertIn(b'"state":"cancelled"', terminal_snapshot)

    def test_corpus_revision_tracks_session_and_runtime_lifecycle_facts_only(
        self,
    ) -> None:
        with _temporary_configured_service() as (service, _, _):
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            initial = read_agent_session_corpus_revision(app_home=service.app_home)
            created = endpoint.create(
                authority_scope="test:agent-sessions",
                idempotency_key="corpus-create",
            )
            after_create = read_agent_session_corpus_revision(app_home=service.app_home)
            endpoint.rename(
                session_id=created.session.session_id,
                title="Canonical corpus title",
                authority_scope="test:agent-sessions",
                idempotency_key="corpus-rename",
            )
            after_rename = read_agent_session_corpus_revision(app_home=service.app_home)
            endpoint.archive(
                session_id=created.session.session_id,
                authority_scope="test:agent-sessions",
                idempotency_key="corpus-archive",
            )
            after_archive = read_agent_session_corpus_revision(app_home=service.app_home)

            append_test_event(
                service.app_home,
                event_type=PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
                plugin_id="ai.branespace.core.spatial_semantics",
            )
            after_steward = read_agent_session_corpus_revision(app_home=service.app_home)
            append_test_event(
                service.app_home,
                event_type="kernel.test.irrelevant",
                plugin_id="ai.branespace.spatial.local_lexical",
            )
            after_irrelevant = read_agent_session_corpus_revision(
                app_home=service.app_home,
            )
            append_test_event(
                service.app_home,
                event_type=AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
                plugin_id="not-a-plugin-lifecycle-payload",
            )
            after_completion = read_agent_session_corpus_revision(
                app_home=service.app_home,
            )

            provider_revisions: list[int] = []
            for event_type in (
                PLUGIN_INSTALLED_EVENT_TYPE,
                PLUGIN_ENABLED_EVENT_TYPE,
                PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
                PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                PLUGIN_DISABLED_EVENT_TYPE,
                PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
            ):
                append_test_event(
                    service.app_home,
                    event_type=event_type,
                    plugin_id="ai.branespace.spatial.local_lexical",
                )
                provider_revisions.append(
                    read_agent_session_corpus_revision(app_home=service.app_home)
                )

        self.assertGreaterEqual(initial, 0)
        self.assertEqual(after_create, initial)
        self.assertGreater(after_rename, after_create)
        self.assertGreater(after_archive, after_rename)
        self.assertGreater(after_steward, after_archive)
        self.assertEqual(after_irrelevant, after_steward)
        self.assertGreater(after_completion, after_irrelevant)
        self.assertEqual(provider_revisions, sorted(provider_revisions))
        self.assertEqual(len(set(provider_revisions)), len(provider_revisions))
        self.assertGreater(provider_revisions[0], after_completion)

    def test_corpus_revision_http_wait_is_authorized_bounded_and_metadata_only(
        self,
    ) -> None:
        endpoint = _CorpusRevisionEndpoint([7, 7, 8])
        client = TestClient(route_app(endpoint))
        denied_endpoint = _CorpusRevisionEndpoint([7])
        denied = TestClient(route_app(denied_endpoint, verifier=_Verifier(False)))
        with patch(
            "branespace.surfaces.http.features.agents.agent_sessions.routes.CORPUS_REVISION_POLL_SECONDS",
            0.001,
        ):
            changed = client.get(
                f"{PATH}/corpus-revision?after_revision=7&wait_ms=100",
                headers=AUTHORIZATION,
            )
        timed_out = TestClient(route_app(_CorpusRevisionEndpoint([8]))).get(
            f"{PATH}/corpus-revision?after_revision=8&wait_ms=0",
            headers=AUTHORIZATION,
        )
        unauthorized = denied.get(
            f"{PATH}/corpus-revision?after_revision=0&wait_ms=0",
            headers=AUTHORIZATION,
        )
        invalid = client.get(
            f"{PATH}/corpus-revision?after_revision=0&wait_ms=0&raw=private",
            headers=AUTHORIZATION,
        )

        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json(), {"revision": 8, "changed": True, "feedback_only": False})
        self.assertEqual(timed_out.status_code, 200, timed_out.text)
        self.assertEqual(
            timed_out.json(), {"revision": 8, "changed": False, "feedback_only": False}
        )
        self.assertEqual(unauthorized.status_code, 401, unauthorized.text)
        self.assertEqual(denied_endpoint.calls, 0)
        self.assertEqual(invalid.status_code, 422, invalid.text)
        self.assertNotIn("private", invalid.text)
        for response in (changed, timed_out, unauthorized, invalid):
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_corpus_revision_http_read_failure_is_sanitized_unavailable(self) -> None:
        response = TestClient(route_app(_CorpusRevisionEndpoint(error=True))).get(
            f"{PATH}/corpus-revision?after_revision=0&wait_ms=0",
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {"detail": "Agent session corpus revision is unavailable."},
        )

    def test_corpus_revision_http_wait_finishes_when_request_drain_starts(self) -> None:
        async def exercise() -> tuple[object, int]:
            request_drain_signal = asyncio.Event()
            endpoint = _CorpusRevisionEndpoint([0])
            transport = ASGITransport(
                app=route_app(endpoint, request_drain_signal=request_drain_signal)
            )
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                request = asyncio.create_task(
                    client.get(
                        f"{PATH}/corpus-revision?after_revision=0&wait_ms=15000",
                        headers=AUTHORIZATION,
                    )
                )
                while endpoint.calls == 0:
                    await asyncio.sleep(0)
                request_drain_signal.set()
                response = await asyncio.wait_for(request, timeout=0.5)
            return response, endpoint.calls

        response, calls = asyncio.run(exercise())

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"revision": 0, "changed": False, "feedback_only": False})
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(calls, 2)  # Fresh authority/watermark before the drained response.

    def test_corpus_revision_http_task_cancellation_propagates(self) -> None:
        async def exercise() -> None:
            request_drain_signal = asyncio.Event()
            endpoint = _CorpusRevisionEndpoint([0])
            transport = ASGITransport(
                app=route_app(endpoint, request_drain_signal=request_drain_signal)
            )
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                request = asyncio.create_task(
                    client.get(
                        f"{PATH}/corpus-revision?after_revision=0&wait_ms=15000",
                        headers=AUTHORIZATION,
                    )
                )
                while endpoint.calls == 0:
                    await asyncio.sleep(0)
                request.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await request

        asyncio.run(exercise())

    def test_corpus_revision_client_disconnect_is_not_task_cancellation(self) -> None:
        async def exercise():
            endpoint = _CorpusRevisionEndpoint([0])
            services = route_services(endpoint)
            request = _CorpusRevisionDisconnectRequest()
            return await wait_for_agent_session_corpus_revision(
                request=request,
                services=services,
                authorization=["Bearer local-secret"],
            )

        response = asyncio.run(exercise())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.body, b'{"revision":0,"changed":false,"feedback_only":false}')


class SessionStreamRequestDrainTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        service, preset_id, preset_revision = configured_service(Path(directory.name))
        self.addCleanup(service.close)
        endpoint = AppAgentSessionEndpoint(service=service, worker=None)
        created = endpoint.create(
            authority_scope="test:agent-sessions", idempotency_key="drain-create"
        )
        self.session_id = created.session.session_id
        endpoint.submit_turn(
            session_id=self.session_id,
            preset_id=preset_id,
            preset_revision=preset_revision,
            model_id=None,
            text_blocks=("Wait for an authoritative lifecycle result.",),
            authority_scope="test:agent-sessions",
            idempotency_key="drain-submit",
        )
        self.initial = endpoint.get(session_id=self.session_id, limit=100, after_sequence=None)
        self.endpoint = SimpleNamespace(
            get=Mock(return_value=self.initial),
            activity_snapshot=Mock(return_value=()),
            open_corpus_revision_wait=Mock(
                return_value=SimpleNamespace(
                    changed=Mock(return_value=True),
                    close=Mock(),
                )
            ),
        )

    def stream(self, drain):
        return _session_stream(
            request=_NeverDisconnectedRequest(),
            endpoint=self.endpoint,
            session_id=self.session_id,
            limit=100,
            initial=self.initial,
            request_drain_signal=drain,
        )

    def test_http_stream_finishes_when_request_drain_starts_during_poll_wait(self) -> None:
        async def exercise():
            drain = asyncio.Event()
            transport = ASGITransport(app=route_app(self.endpoint, request_drain_signal=drain))
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                request = asyncio.create_task(
                    client.get(f"{PATH}/{self.session_id}/stream", headers=AUTHORIZATION)
                )
                while not self.endpoint.activity_snapshot.called:
                    await asyncio.sleep(0)
                await asyncio.sleep(0.01)
                drain.set()
                return await asyncio.wait_for(request, timeout=0.5)

        with patch(
            "branespace.surfaces.http.features.agents.agent_sessions.observation."
            "SESSION_STREAM_POLL_SECONDS",
            5.0,
        ):
            response = asyncio.run(exercise())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.text.count("event: session\n"), 1)
        self.assertIn('"active_turn_state":"queued"', response.text)
        self.assertNotIn("event: unavailable", response.text)
        self.endpoint.get.assert_called_once()
        self.endpoint.activity_snapshot.assert_called_once()

    def test_drain_before_or_after_initial_snapshot_stops_without_endpoint_reads(self) -> None:
        async def exercise(after_snapshot: bool) -> None:
            drain = asyncio.Event()
            stream = self.stream(drain)
            try:
                if after_snapshot:
                    self.assertIn(b"event: session\n", await anext(stream))
                drain.set()
                with self.assertRaises(StopAsyncIteration):
                    await anext(stream)
            finally:
                await stream.aclose()

        for after_snapshot in (False, True):
            with self.subTest(after_snapshot=after_snapshot):
                asyncio.run(exercise(after_snapshot))
        self.endpoint.get.assert_not_called()
        self.endpoint.activity_snapshot.assert_not_called()

    def test_stream_task_cancellation_propagates_during_poll_wait(self) -> None:
        async def exercise() -> None:
            stream = self.stream(asyncio.Event())
            try:
                self.assertIn(b"event: session\n", await anext(stream))
                request = asyncio.create_task(anext(stream))
                while not self.endpoint.activity_snapshot.called:
                    await asyncio.sleep(0)
                await asyncio.sleep(0.01)
                request.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await request
            finally:
                await stream.aclose()

        asyncio.run(exercise())
        self.endpoint.get.assert_not_called()
        self.endpoint.activity_snapshot.assert_called_once()

    def test_drain_during_activity_read_does_not_publish_unavailable(self) -> None:
        async def exercise() -> None:
            drain = asyncio.Event()
            loop = asyncio.get_running_loop()

            def read(*args, **kwargs):
                loop.call_soon_threadsafe(drain.set)
                raise AgentSessionEndpointUnavailable("The old runtime is draining.")

            self.endpoint.activity_snapshot.side_effect = read
            stream = self.stream(drain)
            try:
                await anext(stream)
                with self.assertRaises(StopAsyncIteration):
                    await anext(stream)
            finally:
                await stream.aclose()

        asyncio.run(exercise())
        self.endpoint.get.assert_not_called()
        self.endpoint.activity_snapshot.assert_called_once()

    def test_drain_during_projection_read_does_not_start_latest_turn_read(self) -> None:
        async def exercise() -> None:
            drain = asyncio.Event()
            loop = asyncio.get_running_loop()

            def read(*args, **kwargs):
                loop.call_soon_threadsafe(drain.set)
                return replace(self.initial, turns=())

            self.endpoint.get.side_effect = read
            self.endpoint.get_turn = Mock(side_effect=AssertionError("Read after drain"))
            stream = self.stream(drain)
            try:
                await anext(stream)
                with self.assertRaises(StopAsyncIteration):
                    await asyncio.wait_for(anext(stream), timeout=1.0)
            finally:
                await stream.aclose()

        with patch(
            "branespace.surfaces.http.features.agents.agent_sessions.observation."
            "SESSION_STREAM_PROJECTION_POLL_SECONDS",
            0.0,
        ):
            asyncio.run(exercise())
        self.endpoint.get.assert_called_once()
        self.endpoint.get_turn.assert_not_called()


class CorpusRevisionFeedbackTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        initialize_selected_core(self.home)
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.events = SQLiteEventStore(self.connection)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.command = FeedbackCommand(
            command_id=str(uuid.uuid4()),
            actor_id="local-user",
            context=FeedbackReference("conversations/local", "conversation-a", "watermark-1"),
            target=FeedbackReference("records/local", "target-a", "version-1"),
            kind=CONTEXT_USEFULNESS,
            direction=1,
            strength=1,
            expected_revision=0,
        )
        self.service = AgentSessionService(app_home=self.home, plugin_source_roots=())
        self.addCleanup(self.service.close)
        self.endpoint = AppAgentSessionEndpoint(service=self.service, worker=None)
        self.app = route_app(self.endpoint)

    def record_feedback(self) -> int:
        provider = self.service._execution.provider
        with (
            conversation_storage_scope(self.home) as writer,
            writer.session() as session,
            session.transaction() as scope,
        ):
            self.assertIsNot(writer, provider)
            self.assertIs(writer.local_changes, provider.local_changes)
            assessment = FeedbackService(
                session.feedback,
                session.events,
                session.branes,
                session.transactions,
            ).record(self.command, scope=scope)
        self.command = replace(
            self.command,
            command_id=str(uuid.uuid4()),
            expected_revision=assessment.revision,
            direction=-self.command.direction,
        )
        return read_agent_session_corpus_revision(app_home=self.home)

    def observation(self, after: int) -> dict:
        response = TestClient(self.app).get(
            f"{PATH}/corpus-revision?after_revision={after}&wait_ms=0",
            headers=AUTHORIZATION,
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_feedback_only_is_relative_to_the_requested_interval(self) -> None:
        first = self.record_feedback()
        self.assertEqual(
            self.observation(0),
            {"revision": first, "changed": True, "feedback_only": True},
        )
        append_test_event(self.home, event_type="test.unrelated", plugin_id="irrelevant")
        self.assertEqual(
            self.observation(first),
            {"revision": first, "changed": False, "feedback_only": False},
        )
        second = self.record_feedback()
        self.assertEqual(
            self.observation(first),
            {"revision": second, "changed": True, "feedback_only": True},
        )

    def test_deletion_and_runtime_changes_cannot_be_hidden_by_later_feedback(self) -> None:
        previous = self.record_feedback()
        for event_type in (AGENT_SESSION_DELETED_EVENT_TYPE, PLUGIN_DISABLED_EVENT_TYPE):
            with self.subTest(event_type=event_type):
                changed = append_test_event(self.home, event_type=event_type, plugin_id="plugin")
                latest = self.record_feedback()
                self.assertEqual(
                    self.observation(previous),
                    {"revision": latest, "changed": True, "feedback_only": False},
                )
                self.assertTrue(self.observation(changed)["feedback_only"])
                previous = latest

    def test_projection_job_changes_cannot_be_hidden_by_later_feedback(self) -> None:
        previous = self.record_feedback()
        with self.transactions.transaction():
            job = SQLiteRuntimeStore(self.connection).create_job(
                job_type="relevance.projection.host_local.v1", payload={}
            )
            self.events.append(
                event_type="kernel.job.created",
                actor_id=None,
                source="kernel.runtime",
                payload={"job_id": job.id},
            )
        latest = self.record_feedback()
        self.assertEqual(
            self.observation(previous),
            {"revision": latest, "changed": True, "feedback_only": False},
        )

    def test_a_waiting_client_wakes_on_durable_feedback(self) -> None:
        reads: list[int] = []
        pulses: list[int] = []
        original_corpus_revision = self.endpoint.corpus_revision

        async def exercise():
            loop = asyncio.get_running_loop()
            first_read_done = asyncio.Event()

            def tracked_corpus_revision():
                projection = original_corpus_revision()
                reads.append(projection.revision)
                if len(reads) == 1:
                    loop.call_soon_threadsafe(first_read_done.set)
                return projection

            async with AsyncClient(
                transport=ASGITransport(app=self.app), base_url="http://test"
            ) as client:
                with patch.object(self.endpoint, "corpus_revision", tracked_corpus_revision):
                    pending = asyncio.create_task(
                        client.get(
                            f"{PATH}/corpus-revision?after_revision=0&wait_ms=8000",
                            headers=AUTHORIZATION,
                        )
                    )
                    await asyncio.wait_for(first_read_done.wait(), timeout=3.0)
                    await asyncio.sleep(0)
                    self.assertFalse(pending.done())
                    provider = self.service._execution.provider
                    pulses.append(provider.local_changes.sequence)
                    revision = self.record_feedback()
                    pulses.append(provider.local_changes.sequence)
                    timely, _ = await asyncio.wait({pending}, timeout=3.0)
                    response = await asyncio.wait_for(pending, timeout=10.0)
                    return revision, response, bool(timely)

        revision, response, timely = asyncio.run(exercise())
        self.assertTrue(timely, "Request did not return before the watchdog")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(reads, [0, revision])
        self.assertGreater(pulses[1], pulses[0])
        self.assertEqual(
            response.json(), {"revision": revision, "changed": True, "feedback_only": True}
        )


if __name__ == "__main__":
    unittest.main()
