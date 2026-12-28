from __future__ import annotations

import asyncio
import tempfile
import unittest
import uuid
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from branespace.app.runtime.storage.selection import (
    conversation_storage_scope,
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
from branespace.kernel.domain.agents.sessions.session_turns import (
    new_worker_generation_id,
)
from branespace.kernel.domain.substrate.feedback import (
    CONTEXT_USEFULNESS,
    FeedbackCommand,
    FeedbackReference,
)
from branespace.kernel.services.feedback import FeedbackService
from branespace.surfaces.http.features.agents.agent_sessions.routes import (
    _projection_with_latest_turn,
    _session_stream,
)
from tests.integration.agents.sessions.http_session_fixtures import (
    AUTHORIZATION,
    PATH,
    _CorpusRevisionEndpoint,
    _create_session,
    _DisconnectAfterSnapshotRequest,
    _headers,
    _http_service,
    _NeverDisconnectedRequest,
    _text_turn,
    route_app,
)
from tests.support.agents.runs.session_service import (
    _BlockingSuccessfulAgentRunCommand,
    managed_session_service,
)
from tests.support.substrate.home import initialized_home


def _collect_stream(
    endpoint,
    session_id: str,
    initial,
    *,
    count: int | None = None,
    request=None,
    initial_activity_cursor: dict[str, int] | None = None,
) -> tuple[bytes, ...]:
    async def run() -> tuple[bytes, ...]:
        stream = _session_stream(
            request=request or _NeverDisconnectedRequest(),
            endpoint=endpoint,
            session_id=session_id,
            limit=100,
            initial=initial,
            initial_activity_cursor=initial_activity_cursor,
        )
        try:
            if count is None:
                return tuple([item async for item in stream])
            items: list[bytes] = []
            for _ in range(count):
                try:
                    items.append(await anext(stream))
                except StopAsyncIteration:
                    break
            return tuple(items)
        finally:
            await stream.aclose()

    return asyncio.run(run())


def _submit_stream_turn(endpoint, preset_id, preset_revision, *, key, text):
    created = endpoint.create(
        authority_scope="test:agent-sessions",
        idempotency_key=f"{key}-create",
    )
    session_id = created.session.session_id
    submitted = endpoint.submit_turn(
        session_id=session_id,
        preset_id=preset_id,
        preset_revision=preset_revision,
        model_id=None,
        text_blocks=(text,),
        authority_scope="test:agent-sessions",
        idempotency_key=f"{key}-submit",
    )
    return session_id, submitted


class HttpDurableAgentSessionTests(unittest.TestCase):
    def test_browser_projection_can_disconnect_while_core_finishes_and_a_fresh_client_reopens(
        self,
    ) -> None:
        with managed_session_service() as (service, preset_id, preset_revision):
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
                try:
                    await worker.start()
                    with closing(TestClient(app)) as first_client:
                        created = _create_session(first_client, "disconnect-create")
                        session_id = created.json()["session"]["session_id"]
                        submitted = first_client.post(
                            f"{PATH}/{session_id}/turns",
                            headers=_headers("disconnect-submit"),
                            json=_text_turn(
                                {"preset_id": preset_id, "preset_revision": preset_revision},
                                "Finish after this browser is gone.",
                            ),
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
            with closing(TestClient(app)) as owner, owner:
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
        with managed_session_service() as (service, preset_id, preset_revision):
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
        with _http_service() as (service, preset, open_client):
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            client = open_client(endpoint)
            created = _create_session(client, "http-metadata-create")
            session_id = created.json()["session"]["session_id"]
            renamed = client.patch(
                f"{PATH}/{session_id}",
                headers=_headers("http-metadata-rename"),
                json={"title": "Durable HTTP session"},
            )
            submitted = client.post(
                f"{PATH}/{session_id}/turns",
                headers=_headers("http-cancel-submit"),
                json=_text_turn(preset, "Do not dispatch this turn."),
            )
            turn_id = submitted.json()["turn"]["turn_id"]
            cancelled = client.post(
                f"{PATH}/{session_id}/turns/{turn_id}/cancel",
                headers=_headers("http-cancel-command"),
            )
            archived = client.delete(
                f"{PATH}/{session_id}",
                headers=_headers("http-metadata-archive"),
            )
            hidden = client.get(PATH, headers=AUTHORIZATION)
            retained = client.get(f"{PATH}?include_archived=true", headers=AUTHORIZATION)

            initial = endpoint.get(session_id=session_id, limit=100, after_sequence=None)
            (raw_streamed,) = _collect_stream(endpoint, session_id, initial, count=2)
            streamed = raw_streamed.decode()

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
        with _http_service() as (service, preset, open_client):
            activity_hub = AgentSessionActivityHub()
            endpoint = AppAgentSessionEndpoint(
                service=service,
                worker=None,
                activity_hub=activity_hub,
            )
            client = open_client(endpoint)
            created = _create_session(client, "activity-create")
            session_id = created.json()["session"]["session_id"]
            submitted = client.post(
                f"{PATH}/{session_id}/turns",
                headers=_headers("activity-submit"),
                json=_text_turn(preset, "Stream the real response."),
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
            session_item, activity_item = _collect_stream(endpoint, session_id, initial, count=2)
            reconnected = _collect_stream(
                endpoint,
                session_id,
                initial,
                count=2,
                request=_DisconnectAfterSnapshotRequest(),
                initial_activity_cursor={turn_id: 1},
            )
            reconnected_snapshot = reconnected[0]
            replayed_activity = len(reconnected) > 1

        self.assertIn(b"event: session\n", session_item)
        self.assertIn(b"event: activity\n", activity_item)
        self.assertIn(b'"kind":"output_text_delta"', activity_item)
        self.assertIn(b'"source_class":"model"', activity_item)
        self.assertIn(b'"timestamp":"', activity_item)
        self.assertIn(b'"text":"real provider delta"', activity_item)
        self.assertIn(b"event: session\n", reconnected_snapshot)
        self.assertFalse(replayed_activity)

    @staticmethod
    def _run_corpus_wait_after_first_call(on_waiting):
        async def exercise():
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
                return await on_waiting(request, request_drain_signal, endpoint)

        return asyncio.run(exercise())

    def test_corpus_revision_http_wait_finishes_when_request_drain_starts(self) -> None:
        async def drain_active(request, request_drain_signal, endpoint):
            request_drain_signal.set()
            return await asyncio.wait_for(request, timeout=0.5), endpoint.calls

        response, calls = self._run_corpus_wait_after_first_call(drain_active)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"revision": 0, "changed": False, "feedback_only": False})
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(calls, 2)  # Fresh authority/watermark before the drained response.


class SessionStreamRequestDrainTests(unittest.TestCase):
    def setUp(self) -> None:
        service, preset_id, preset_revision = self.enterContext(managed_session_service())
        endpoint = AppAgentSessionEndpoint(service=service, worker=None)
        self.session_id, _ = _submit_stream_turn(
            endpoint,
            preset_id,
            preset_revision,
            key="drain",
            text="Wait for an authoritative lifecycle result.",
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


class CorpusRevisionFeedbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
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
        with closing(TestClient(self.app)) as client:
            response = client.get(
                f"{PATH}/corpus-revision?after_revision={after}&wait_ms=0",
                headers=AUTHORIZATION,
            )
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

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
