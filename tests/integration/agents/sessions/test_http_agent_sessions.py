from __future__ import annotations

import asyncio
import base64
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from starlette.datastructures import QueryParams

from branespace.app.server.features.agents.agent_sessions import (
    AgentSessionWorker,
    AppAgentSessionEndpoint,
)
from branespace.app.services.agent_sessions import (
    AgentSessionActivityHub,
    read_agent_session_corpus_revision,
)
from branespace.app.services.artifacts import import_artifact
from branespace.app.services.sequential_agent_run_composition_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sessions.session_turns import (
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
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionCorpusRevisionProjection,
    AgentSessionEndpointUnavailable,
)
from branespace.surfaces.http.features.agents.agent_sessions.routes import (
    _projection_with_latest_turn,
    _session_stream,
    wait_for_agent_session_corpus_revision,
)
from tests.integration.agents.sessions.test_agent_sessions import (
    AUTHORITY_SCOPE,
    TEST_COMPUTER_SELECTION_ID,
    _BlockingSuccessfulAgentRunCommand,
    configured_service,
)
from tests.support.agents.runs.session_facts import (
    begin_canonical_agent_run,
    finish_canonical_agent_run,
)
from tests.support.http.fakes import StaticStatusService

PATH = "/api/v1/agent-sessions"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}
PRESENTER_SESSION_ID = "00000000-0000-4000-8000-000000000a48"
SHELL_ORIGIN = "http://127.0.0.1:5173"


class HttpDurableAgentSessionTests(unittest.TestCase):
    def test_generated_pdf_metadata_and_exact_content_are_served_from_core(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            client = TestClient(route_app(AppAgentSessionEndpoint(service=service, worker=None)))
            created = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "pdf-http-create"},
                json={},
            )
            session_id = created.json()["session"]["session_id"]
            submitted = client.post(
                f"{PATH}/{session_id}/turns",
                headers={**AUTHORIZATION, "Idempotency-Key": "pdf-http-submit"},
                json={
                    "preset_id": preset_id,
                    "preset_revision": preset_revision,
                    "model_id": None,
                    "goal": [
                        {
                            "type": "text",
                            "text": "Create a one-page PDF about John von Neumann.",
                        }
                    ],
                },
            )
            turn_id = submitted.json()["turn"]["turn_id"]
            generation_id = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation_id)
            self.assertIsNotNone(claimed)
            assert claimed is not None
            history = service.read_bounded_conversation_history(
                claimed=claimed,
                generation_id=generation_id,
                authority_revalidator=lambda _permissions: None,
            )
            fixture = begin_canonical_agent_run(
                app_home=service.app_home,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=f"agent-session-turn-{turn_id}",
                agent_provider_id=claimed.selection.agent_provider_id,
                model_provider_id=claimed.selection.model_provider_id,
                model_id=claimed.selection.model_id,
                execution_profile=claimed.execution_profile,
                request_payload={
                    "schema_version": 1,
                    "goal": [
                        {
                            "type": "text",
                            "text": "Create a one-page PDF about John von Neumann.",
                        }
                    ],
                },
            )
            result = finish_canonical_agent_run(fixture, outcome="completed")
            pdf = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\n%%EOF\n"
            service.complete_turn(
                claimed=claimed,
                generation_id=generation_id,
                response_payload={
                    "schema_version": 1,
                    "job_id": result.lifecycle.job_id,
                    "run_id": result.lifecycle.run_id,
                    "move_id": result.lifecycle.move_id,
                    "output": [{"type": "text", "text": "Created the PDF."}],
                    "artifacts": [
                        {
                            "display_name": "john-von-neumann.pdf",
                            "media_type": "application/pdf",
                            "content_base64": base64.b64encode(pdf).decode("ascii"),
                        }
                    ],
                },
                agent_run_invocation_id=result.invocation_id,
                model_invocation_terminal_event_id=result.model_terminal_event_id,
                model_input_message_ids=tuple(message.message_id for message in history.messages),
                agent_run_authority_scope=AUTHORITY_SCOPE,
            )

            reopened = client.get(f"{PATH}/{session_id}", headers=AUTHORIZATION)
            artifact = reopened.json()["turns"][0]["output_artifacts"][0]
            content = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}/artifacts/"
                f"{artifact['artifact_version_id']}/content",
                headers=AUTHORIZATION,
            )
            unauthenticated = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}/artifacts/"
                f"{artifact['artifact_version_id']}/content",
            )

        self.assertEqual(reopened.status_code, 200, reopened.text)
        self.assertEqual(artifact["display_name"], "john-von-neumann.pdf")
        self.assertEqual(content.status_code, 200, content.text)
        self.assertEqual(content.content, pdf)
        self.assertEqual(content.headers["content-type"], "application/pdf")
        self.assertEqual(content.headers["cache-control"], "no-store")
        self.assertEqual(content.headers["x-content-type-options"], "nosniff")
        self.assertEqual(unauthenticated.status_code, 401)

    def test_contextual_turn_accepts_and_reopens_exact_confirmed_attachment_selectors(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            imported = import_artifact(
                home=service.app_home,
                plugin_source_roots=(Path(__file__).resolve().parents[4] / "plugins",),
                content=b"exact http attachment",
                display_name="diagram.png",
                media_type="image/png",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            foreign = import_artifact(
                home=service.app_home,
                plugin_source_roots=(Path(__file__).resolve().parents[4] / "plugins",),
                content=b"foreign http attachment",
                display_name="foreign.png",
                media_type="image/png",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            client = TestClient(route_app(AppAgentSessionEndpoint(service=service, worker=None)))
            created = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "contextual-http-create"},
                json={},
            )
            session_id = created.json()["session"]["session_id"]
            selector = {
                "position": 1,
                "artifact_id": imported.artifact_id,
                "artifact_version_id": imported.version_id,
                "content_object_id": imported.content_object_id,
                "display_name": imported.display_name,
                "media_type": imported.media_type,
                "size_bytes": imported.content_size_bytes,
            }
            unconfirmed = client.post(
                f"{PATH}/{session_id}/turns",
                headers={
                    **AUTHORIZATION,
                    "Idempotency-Key": "contextual-http-unconfirmed",
                },
                json={
                    "preset_id": preset_id,
                    "preset_revision": preset_revision,
                    "model_id": None,
                    "goal": [{"type": "text", "text": "Inspect the diagram."}],
                    "attachments": [selector],
                    "attachment_egress_confirmed": False,
                },
            )
            submitted = client.post(
                f"{PATH}/{session_id}/turns",
                headers={
                    **AUTHORIZATION,
                    "Idempotency-Key": "contextual-http-confirmed",
                },
                json={
                    "preset_id": preset_id,
                    "preset_revision": preset_revision,
                    "model_id": None,
                    "goal": [{"type": "text", "text": "Inspect the diagram."}],
                    "attachments": [selector],
                    "attachment_egress_confirmed": True,
                },
            )
            reopened = client.get(f"{PATH}/{session_id}", headers=AUTHORIZATION)
            turn_id = submitted.json()["turn"]["turn_id"]
            content = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}/artifacts/{imported.version_id}/content",
                headers=AUTHORIZATION,
            )
            foreign_artifact = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}/artifacts/{foreign.version_id}/content",
                headers=AUTHORIZATION,
            )
            foreign_session = client.get(
                f"{PATH}/00000000-0000-4000-8000-000000000000/turns/{turn_id}/artifacts/"
                f"{imported.version_id}/content",
                headers=AUTHORIZATION,
            )
            unauthenticated = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}/artifacts/{imported.version_id}/content",
            )
            archived = client.delete(
                f"{PATH}/{session_id}",
                headers={
                    **AUTHORIZATION,
                    "Idempotency-Key": "contextual-http-content-archive",
                },
            )
            archived_content = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}/artifacts/{imported.version_id}/content",
                headers=AUTHORIZATION,
            )

        self.assertEqual(unconfirmed.status_code, 422, unconfirmed.text)
        self.assertNotIn("exact http attachment", unconfirmed.text)
        self.assertEqual(submitted.status_code, 202, submitted.text)
        self.assertEqual(submitted.json()["turn"]["attachments"], [selector])
        self.assertTrue(submitted.json()["turn"]["attachment_egress_confirmed"])
        self.assertEqual(reopened.json()["turns"][0]["attachments"], [selector])
        self.assertTrue(reopened.json()["turns"][0]["attachment_egress_confirmed"])
        self.assertEqual(content.status_code, 200, content.text)
        self.assertEqual(content.content, b"exact http attachment")
        self.assertEqual(content.headers["content-type"], "image/png")
        self.assertEqual(content.headers["cache-control"], "no-store")
        self.assertEqual(content.headers["x-content-type-options"], "nosniff")
        self.assertEqual(foreign_artifact.status_code, 404, foreign_artifact.text)
        self.assertEqual(foreign_session.status_code, 404, foreign_session.text)
        self.assertEqual(unauthenticated.status_code, 401, unauthenticated.text)
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertEqual(archived_content.status_code, 404, archived_content.text)

    def test_browser_projection_can_disconnect_while_core_finishes_and_a_fresh_client_reopens(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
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
                    with TestClient(app) as first_client:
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

                    with TestClient(app) as reopened_client:
                        reopened = reopened_client.get(
                            f"{PATH}/{session_id}",
                            headers=AUTHORIZATION,
                        )
                    return session_id, turn_id, reopened.json()
                finally:
                    command.release.set()
                    await worker.stop()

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
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            created = endpoint.create(
                authority_scope="test:agent-sessions",
                idempotency_key="stream-page-create",
            )
            turn_ids: list[str] = []
            for index in range(2):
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
            turn_ids,
        )

    def test_metadata_cancellation_and_lifecycle_stream_share_the_same_projection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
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

    def test_permanent_deletion_is_archived_only_idempotent_and_absent_afterward(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, _, _ = configured_service(Path(tmpdir))
            client = TestClient(route_app(AppAgentSessionEndpoint(service=service, worker=None)))
            created = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "http-delete-create"},
                json={},
            )
            session_id = created.json()["session"]["session_id"]
            rejected = client.post(
                f"{PATH}/{session_id}/delete-permanently",
                headers={**AUTHORIZATION, "Idempotency-Key": "http-delete-rejected"},
            )
            archived = client.delete(
                f"{PATH}/{session_id}",
                headers={**AUTHORIZATION, "Idempotency-Key": "http-delete-archive"},
            )
            deleted = client.post(
                f"{PATH}/{session_id}/delete-permanently",
                headers={**AUTHORIZATION, "Idempotency-Key": "http-delete-confirmed"},
            )
            duplicate = client.post(
                f"{PATH}/{session_id}/delete-permanently",
                headers={**AUTHORIZATION, "Idempotency-Key": "http-delete-confirmed"},
            )
            listed = client.get(f"{PATH}?include_archived=true", headers=AUTHORIZATION)
            missing = client.get(f"{PATH}/{session_id}", headers=AUTHORIZATION)

        self.assertEqual(rejected.status_code, 409, rejected.text)
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertEqual(
            deleted.json(),
            {
                "session_id": session_id,
                "deleted": True,
                "duplicate": False,
                "content_cleanup_pending": False,
            },
        )
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(listed.json()["sessions"], [])
        self.assertEqual(missing.status_code, 404, missing.text)

    def test_lifecycle_stream_multiplexes_exact_sanitized_live_activity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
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
        with tempfile.TemporaryDirectory() as tmpdir:
            service, _, _ = configured_service(Path(tmpdir))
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
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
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
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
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

    def test_create_submit_list_and_reload_are_core_backed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            client = TestClient(route_app(AppAgentSessionEndpoint(service=service, worker=None)))

            created = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "create-http-session"},
                json={},
            )
            duplicate = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "create-http-session"},
                json={},
            )
            session_id = created.json()["session"]["session_id"]
            submitted = client.post(
                f"{PATH}/{session_id}/turns",
                headers={**AUTHORIZATION, "Idempotency-Key": "submit-http-turn"},
                json={
                    "preset_id": preset_id,
                    "preset_revision": preset_revision,
                    "model_id": "per-run-model",
                    "goal": [{"type": "text", "text": "Continue without this page."}],
                },
            )
            listed = client.get(PATH, headers=AUTHORIZATION)
            reopened = client.get(f"{PATH}/{session_id}", headers=AUTHORIZATION)
            turn_id = submitted.json()["turn"]["turn_id"]
            inspected = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}",
                headers=AUTHORIZATION,
            )

        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(submitted.status_code, 202, submitted.text)
        self.assertEqual(submitted.json()["turn"]["state"], "queued")
        self.assertIsNone(submitted.json()["turn"]["provider_failure_code"])
        self.assertEqual(submitted.json()["turn"]["selection"]["model_id"], "per-run-model")
        self.assertEqual(listed.json()["sessions"][0]["session_id"], session_id)
        self.assertEqual(reopened.json()["session"]["turn_count"], 1)
        self.assertEqual(
            reopened.json()["turns"][0]["submitted_text_blocks"],
            ["Continue without this page."],
        )
        self.assertIsNone(reopened.json()["turns"][0]["provider_failure_code"])
        self.assertEqual(inspected.json()["turn_id"], turn_id)
        self.assertIsNone(inspected.json()["provider_failure_code"])
        for response in (created, duplicate, submitted, listed, reopened, inspected):
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_sequential_turn_requires_and_forwards_exact_web_presenter_headers(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            created = endpoint.create(
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="presenter-http-create",
            )
            projection = endpoint.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Bounded projection fixture.",),
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="presenter-http-fixture",
            )
            recording = _RecordingTurnSubmitEndpoint(projection)
            client = TestClient(route_app(recording))
            response = client.post(
                f"{PATH}/{created.session.session_id}/turns",
                headers={
                    **AUTHORIZATION,
                    "Idempotency-Key": "presenter-http-submit",
                    "Origin": SHELL_ORIGIN,
                    "Branespace-Presenter-Session-Id": PRESENTER_SESSION_ID,
                },
                json={
                    "preset_id": preset_id,
                    "preset_revision": preset_revision,
                    "sequential_preset_id": "sequential-preset",
                    "sequential_preset_revision": "sequential-revision",
                    "model_id": None,
                    "goal": [{"type": "text", "text": "Use the computer."}],
                },
            )

        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(len(recording.submissions), 1)
        self.assertEqual(
            recording.submissions[0]["web_presenter_session_id"],
            PRESENTER_SESSION_ID,
        )
        self.assertEqual(recording.submissions[0]["shell_origin"], SHELL_ORIGIN)
        self.assertNotIn(PRESENTER_SESSION_ID, response.text)
        self.assertNotIn(SHELL_ORIGIN, response.text)

    def test_exact_sequential_retry_replays_before_fresh_presenter_preacceptance(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            sequential = create_sequential_agent_run_composition_preset_v5(
                home=service.app_home,
                display_name="Standard agent",
                agent_provider_id="ai.example.agent.sequential_trusted_host",
                agent_provider_plugin_id="ai.example.agent",
                model_provider_id="ai.example.model.default",
                model_provider_plugin_id="ai.example.model",
                model_id="example-model",
                memory_mode="bound",
                memory_plugin_id="ai.example.memory",
                memory_recall_provider_id="ai.example.memory.recall",
                memory_observe_provider_id="ai.example.memory.observe",
                memory_scope_id="default",
                computer_selection_id=TEST_COMPUTER_SELECTION_ID,
                image_generation_provider_id=None,
                image_generation_provider_plugin_id=None,
                image_generation_model_id=None,
                web_search_provider_id=None,
                web_search_provider_plugin_id=None,
                web_search_model_id=None,
                command_origin="local.cli",
            ).preset
            control = _SequentialControl()
            endpoint = AppAgentSessionEndpoint(
                service=service,
                worker=None,
                sequential_control=control,
            )
            client = TestClient(route_app(endpoint))
            created = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "presenter-replay-create"},
                json={},
            )
            session_id = created.json()["session"]["session_id"]
            body = {
                "preset_id": preset_id,
                "preset_revision": preset_revision,
                "sequential_preset_id": sequential.preset_id,
                "sequential_preset_revision": sequential.revision,
                "model_id": None,
                "goal": [{"type": "text", "text": "Use the computer."}],
            }
            headers = {
                **AUTHORIZATION,
                "Idempotency-Key": "presenter-replay-submit",
                "Origin": SHELL_ORIGIN,
                "Branespace-Presenter-Session-Id": PRESENTER_SESSION_ID,
            }
            accepted = client.post(
                f"{PATH}/{session_id}/turns",
                headers=headers,
                json=body,
            )
            control.presenter_available = False
            duplicate = client.post(
                f"{PATH}/{session_id}/turns",
                headers=headers,
                json=body,
            )
            changed_selector = client.post(
                f"{PATH}/{session_id}/turns",
                headers={
                    **headers,
                    "Branespace-Presenter-Session-Id": ("00000000-0000-4000-8000-000000000a49"),
                },
                json=body,
            )
            fresh_key = client.post(
                f"{PATH}/{session_id}/turns",
                headers={**headers, "Idempotency-Key": "presenter-replay-fresh"},
                json=body,
            )

        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertFalse(accepted.json()["duplicate"])
        self.assertEqual(duplicate.status_code, 202, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(
            duplicate.json()["turn"]["turn_id"],
            accepted.json()["turn"]["turn_id"],
        )
        self.assertEqual(changed_selector.status_code, 422, changed_selector.text)
        self.assertEqual(fresh_key.status_code, 503, fresh_key.text)
        self.assertEqual(len(control.presenter_resolution_calls), 2)
        self.assertNotIn(PRESENTER_SESSION_ID, duplicate.text)

    def test_sequential_turn_rejects_missing_duplicate_or_noncanonical_presenter_headers(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            created = endpoint.create(
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="presenter-invalid-create",
            )
            projection = endpoint.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Bounded projection fixture.",),
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="presenter-invalid-fixture",
            )
            recording = _RecordingTurnSubmitEndpoint(projection)
            client = TestClient(route_app(recording))
            body = {
                "preset_id": preset_id,
                "preset_revision": preset_revision,
                "sequential_preset_id": "sequential-preset",
                "sequential_preset_revision": "sequential-revision",
                "model_id": None,
                "goal": [{"type": "text", "text": "Use the computer."}],
            }
            missing = client.post(
                f"{PATH}/{created.session.session_id}/turns",
                headers={
                    **AUTHORIZATION,
                    "Idempotency-Key": "presenter-missing",
                    "Origin": SHELL_ORIGIN,
                },
                json=body,
            )
            duplicate = client.post(
                f"{PATH}/{created.session.session_id}/turns",
                headers=[
                    ("Authorization", "Bearer local-secret"),
                    ("Idempotency-Key", "presenter-duplicate"),
                    ("Origin", SHELL_ORIGIN),
                    ("Branespace-Presenter-Session-Id", PRESENTER_SESSION_ID),
                    (
                        "Branespace-Presenter-Session-Id",
                        "00000000-0000-4000-8000-000000000149",
                    ),
                ],
                json=body,
            )
            noncanonical = client.post(
                f"{PATH}/{created.session.session_id}/turns",
                headers={
                    **AUTHORIZATION,
                    "Idempotency-Key": "presenter-noncanonical",
                    "Origin": SHELL_ORIGIN,
                    "Branespace-Presenter-Session-Id": PRESENTER_SESSION_ID.upper(),
                },
                json=body,
            )

        for response in (missing, duplicate, noncanonical):
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(recording.submissions, [])

    def test_sequential_turn_rejects_missing_duplicate_remote_or_noncanonical_origin(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            created = endpoint.create(
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="origin-invalid-create",
            )
            projection = endpoint.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Bounded projection fixture.",),
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="origin-invalid-fixture",
            )
            recording = _RecordingTurnSubmitEndpoint(projection)
            client = TestClient(route_app(recording))
            body = {
                "preset_id": preset_id,
                "preset_revision": preset_revision,
                "sequential_preset_id": "sequential-preset",
                "sequential_preset_revision": "sequential-revision",
                "model_id": None,
                "goal": [{"type": "text", "text": "Use the computer."}],
            }
            base_headers = [
                ("Authorization", "Bearer local-secret"),
                ("Branespace-Presenter-Session-Id", PRESENTER_SESSION_ID),
            ]
            missing = client.post(
                f"{PATH}/{created.session.session_id}/turns",
                headers=[*base_headers, ("Idempotency-Key", "origin-missing")],
                json=body,
            )
            duplicate = client.post(
                f"{PATH}/{created.session.session_id}/turns",
                headers=[
                    *base_headers,
                    ("Idempotency-Key", "origin-duplicate"),
                    ("Origin", SHELL_ORIGIN),
                    ("Origin", "http://localhost:5173"),
                ],
                json=body,
            )
            remote = client.post(
                f"{PATH}/{created.session.session_id}/turns",
                headers=[
                    *base_headers,
                    ("Idempotency-Key", "origin-remote"),
                    ("Origin", "https://example.invalid:443"),
                ],
                json=body,
            )
            noncanonical = client.post(
                f"{PATH}/{created.session.session_id}/turns",
                headers=[
                    *base_headers,
                    ("Idempotency-Key", "origin-noncanonical"),
                    ("Origin", f"{SHELL_ORIGIN}/"),
                ],
                json=body,
            )

        for response in (missing, duplicate, remote, noncanonical):
            self.assertEqual(response.status_code, 401, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(recording.submissions, [])

    def test_nonsequential_turn_ignores_normal_origin_but_rejects_presenter_selector(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            created = endpoint.create(
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="generic-origin-create",
            )
            projection = endpoint.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Bounded projection fixture.",),
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="generic-origin-fixture",
            )
            recording = _RecordingTurnSubmitEndpoint(projection)
            client = TestClient(route_app(recording))
            body = {
                "preset_id": preset_id,
                "preset_revision": preset_revision,
                "model_id": None,
                "goal": [{"type": "text", "text": "Use one move."}],
            }
            accepted = client.post(
                f"{PATH}/{created.session.session_id}/turns",
                headers={
                    **AUTHORIZATION,
                    "Idempotency-Key": "generic-origin-accepted",
                    "Origin": "https://example.invalid",
                },
                json=body,
            )
            rejected = client.post(
                f"{PATH}/{created.session.session_id}/turns",
                headers={
                    **AUTHORIZATION,
                    "Idempotency-Key": "generic-origin-rejected",
                    "Origin": SHELL_ORIGIN,
                    "Branespace-Presenter-Session-Id": PRESENTER_SESSION_ID,
                },
                json=body,
            )

        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertEqual(rejected.status_code, 422, rejected.text)
        self.assertEqual(len(recording.submissions), 1)
        self.assertIsNone(recording.submissions[0]["web_presenter_session_id"])
        self.assertIsNone(recording.submissions[0]["shell_origin"])

    def test_turn_sequential_challenge_is_scoped_to_an_existing_session_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            control = _SequentialControl()
            endpoint = AppAgentSessionEndpoint(
                service=service,
                worker=None,
                sequential_control=control,
            )
            client = TestClient(route_app(endpoint))
            created = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "challenge-create"},
                json={},
            )
            session_id = created.json()["session"]["session_id"]
            submitted = client.post(
                f"{PATH}/{session_id}/turns",
                headers={**AUTHORIZATION, "Idempotency-Key": "challenge-submit"},
                json={
                    "preset_id": preset_id,
                    "preset_revision": preset_revision,
                    "model_id": None,
                    "goal": [{"type": "text", "text": "Use a computer tool."}],
                },
            )
            turn_id = submitted.json()["turn"]["turn_id"]

            inactive = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}/sequential-challenge",
                headers=AUTHORIZATION,
            )
            control.challenge_ids[turn_id] = "challenge-exact"
            active = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}/sequential-challenge",
                headers=AUTHORIZATION,
            )
            unauthenticated = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}/sequential-challenge",
            )
            wrong_session = client.get(
                f"{PATH}/00000000-0000-4000-8000-000000000000/turns/{turn_id}/sequential-challenge",
                headers=AUTHORIZATION,
            )

        self.assertEqual(inactive.status_code, 200, inactive.text)
        self.assertEqual(
            inactive.json(),
            {
                "schema_id": "conversation.turn.sequential_challenge.v1",
                "schema_version": 1,
                "state": "none",
                "challenge_id": None,
            },
        )
        self.assertEqual(active.status_code, 200, active.text)
        self.assertEqual(active.json()["state"], "active")
        self.assertEqual(active.json()["challenge_id"], "challenge-exact")
        self.assertEqual(active.headers["cache-control"], "no-store")
        self.assertEqual(unauthenticated.status_code, 401)
        self.assertEqual(wrong_session.status_code, 404)

    def test_nullable_provider_failure_code_is_projected_through_every_turn_shape(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            endpoint = AppAgentSessionEndpoint(
                service=service,
                worker=None,
                provider_failure_code_reader=lambda _turn: "timeout",
            )
            client = TestClient(route_app(endpoint))
            created = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "failure-code-create"},
                json={},
            )
            session_id = created.json()["session"]["session_id"]
            submitted = client.post(
                f"{PATH}/{session_id}/turns",
                headers={**AUTHORIZATION, "Idempotency-Key": "failure-code-submit"},
                json={
                    "preset_id": preset_id,
                    "preset_revision": preset_revision,
                    "model_id": None,
                    "goal": [{"type": "text", "text": "Project one safe code."}],
                },
            )
            turn_id = submitted.json()["turn"]["turn_id"]
            reopened = client.get(f"{PATH}/{session_id}", headers=AUTHORIZATION)
            inspected = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}",
                headers=AUTHORIZATION,
            )

        self.assertEqual(submitted.json()["turn"]["provider_failure_code"], "timeout")
        self.assertEqual(reopened.json()["turns"][0]["provider_failure_code"], "timeout")
        self.assertEqual(inspected.json()["provider_failure_code"], "timeout")

    def test_invalid_or_unavailable_provider_failure_diagnostic_projects_null(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = AppAgentSessionEndpoint(service=service, worker=None).create(
                authority_scope="test:agent-sessions",
                idempotency_key="invalid-failure-code-create",
            )
            submitted = AppAgentSessionEndpoint(service=service, worker=None).submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Keep raw provider text out.",),
                authority_scope="test:agent-sessions",
                idempotency_key="invalid-failure-code-submit",
            )
            invalid_endpoint = AppAgentSessionEndpoint(
                service=service,
                worker=None,
                provider_failure_code_reader=lambda _turn: "raw provider request req_123",
            )
            unavailable_endpoint = AppAgentSessionEndpoint(
                service=service,
                worker=None,
                provider_failure_code_reader=lambda _turn: (_ for _ in ()).throw(
                    RuntimeError("diagnostic unavailable")
                ),
            )

            invalid = invalid_endpoint.get_turn(
                session_id=created.session.session_id,
                turn_id=submitted.turn.turn_id,
            )
            unavailable = unavailable_endpoint.get_turn(
                session_id=created.session.session_id,
                turn_id=submitted.turn.turn_id,
            )

        self.assertIsNone(invalid.provider_failure_code)
        self.assertIsNone(unavailable.provider_failure_code)

    def test_corpus_revision_tracks_session_and_exact_semantic_provider_facts_only(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, _, _ = configured_service(Path(tmpdir))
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
        self.assertEqual(after_steward, after_archive)
        self.assertEqual(after_irrelevant, after_archive)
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
        self.assertEqual(changed.json(), {"revision": 8, "changed": True})
        self.assertEqual(timed_out.status_code, 200, timed_out.text)
        self.assertEqual(timed_out.json(), {"revision": 8, "changed": False})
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
        self.assertEqual(response.json(), {"revision": 0, "changed": False})
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(calls, 1)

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
        self.assertEqual(response.body, b'{"revision":0,"changed":false}')

    def test_authority_precedes_private_body_and_query_validation(self) -> None:
        endpoint = _FailIfCalledEndpoint()
        denied = TestClient(route_app(endpoint, verifier=_Verifier(False)))

        private_body = denied.post(
            f"{PATH}/not-an-id/turns",
            headers={**AUTHORIZATION, "Idempotency-Key": "private-key"},
            content="private-sentinel-not-json",
        )
        private_query = denied.get(
            f"{PATH}?private-sentinel=raw",
            headers=AUTHORIZATION,
        )
        private_presenter = denied.post(
            f"{PATH}/not-an-id/turns",
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Idempotency-Key", "private-presenter-key"),
                ("Origin", "https://private-origin.invalid:443"),
                ("Branespace-Presenter-Session-Id", "private-presenter-one"),
                ("Branespace-Presenter-Session-Id", "private-presenter-two"),
            ],
            content="private-sentinel-not-json",
        )

        for response in (private_body, private_query, private_presenter):
            self.assertEqual(response.status_code, 401, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(endpoint.calls, 0)

    def test_closed_body_and_exact_idempotency_are_enforced(self) -> None:
        endpoint = _FailIfCalledEndpoint()
        client = TestClient(route_app(endpoint))
        extra = client.post(
            PATH,
            headers={**AUTHORIZATION, "Idempotency-Key": "create-extra"},
            json={"private-sentinel": "raw"},
        )
        missing_key = client.post(PATH, headers=AUTHORIZATION, json={})
        duplicate_key = client.post(
            PATH,
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Idempotency-Key", "one"),
                ("Idempotency-Key", "two"),
            ],
            json={},
        )

        self.assertEqual(extra.status_code, 422, extra.text)
        self.assertNotIn("private-sentinel", extra.text)
        self.assertNotIn("raw", extra.text)
        self.assertEqual(missing_key.status_code, 422, missing_key.text)
        self.assertEqual(duplicate_key.status_code, 422, duplicate_key.text)
        self.assertEqual(endpoint.calls, 0)

    def test_each_read_route_rejects_irrelevant_or_duplicate_query_parameters(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, _, _ = configured_service(Path(tmpdir))
            client = TestClient(route_app(AppAgentSessionEndpoint(service=service, worker=None)))
            created = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "create-query-session"},
                json={},
            )
            session_id = created.json()["session"]["session_id"]

            list_cursor = client.get(f"{PATH}?after_sequence=0", headers=AUTHORIZATION)
            session_unknown = client.get(
                f"{PATH}/{session_id}?unknown=1",
                headers=AUTHORIZATION,
            )
            duplicate_limit = client.get(
                f"{PATH}/{session_id}?limit=1&limit=2",
                headers=AUTHORIZATION,
            )

        self.assertEqual(list_cursor.status_code, 422, list_cursor.text)
        self.assertEqual(session_unknown.status_code, 422, session_unknown.text)
        self.assertEqual(duplicate_limit.status_code, 422, duplicate_limit.text)
        for response in (list_cursor, session_unknown, duplicate_limit):
            self.assertEqual(response.headers["cache-control"], "no-store")


def route_app(endpoint, *, verifier=None, request_drain_signal=None):
    return create_asgi_app(
        services=route_services(
            endpoint,
            verifier=verifier,
            request_drain_signal=request_drain_signal,
        )
    )


def route_services(endpoint, *, verifier=None, request_drain_signal=None):
    return HttpServices(
        status_service=StaticStatusService(
            KernelStatus(
                checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
            )
        ),
        request_drain_signal=request_drain_signal,
        local_http_command_authority_verifier=verifier or _Verifier(True),
        agent_session_endpoint=endpoint,
    )


def append_test_event(
    app_home: Path,
    *,
    event_type: str,
    plugin_id: str,
) -> int:
    with closing(connect_database(database_path(app_home))) as connection, connection:
        event = SQLiteEventStore(connection).append(
            event_type=event_type,
            actor_id=None,
            source="test.corpus_revision",
            payload={"plugin_id": plugin_id},
        )
    return event.sequence


class _CorpusRevisionEndpoint:
    def __init__(
        self,
        revisions: list[int] | None = None,
        *,
        error: bool = False,
    ) -> None:
        self._revisions = list(revisions or [0])
        self._error = error
        self.calls = 0

    def corpus_revision(self) -> AgentSessionCorpusRevisionProjection:
        self.calls += 1
        if self._error:
            raise AgentSessionEndpointUnavailable("Agent session corpus revision is unavailable.")
        revision = self._revisions.pop(0) if len(self._revisions) > 1 else self._revisions[0]
        return AgentSessionCorpusRevisionProjection(revision=revision)


class _Verifier:
    def __init__(self, allowed: bool) -> None:
        self._allowed = allowed

    @property
    def authority_scope(self) -> str:
        return "test:agent-sessions"

    def verify(self, *, authorization_header: str | None):
        return LocalHttpCommandAuthorityDecision(
            allowed=self._allowed,
            reason="allowed" if self._allowed else "denied",
            authority_scope=self.authority_scope if self._allowed else None,
        )

    def idempotency_key_collides_with_authority(self, *, idempotency_key: str) -> bool:
        return idempotency_key in {"local-secret", "Bearer local-secret"}


class _SequentialControl:
    def __init__(self) -> None:
        self.challenge_ids: dict[str, str] = {}
        self.presenter_available = True
        self.presenter_resolution_calls: list[dict[str, str]] = []

    def resolve_presenter_session_for_turn_submission(
        self,
        *,
        web_presenter_session_id: str,
        shell_origin: str,
        authority_scope: str,
    ) -> str | None:
        self.presenter_resolution_calls.append(
            {
                "web_presenter_session_id": web_presenter_session_id,
                "shell_origin": shell_origin,
                "authority_scope": authority_scope,
            }
        )
        return web_presenter_session_id if self.presenter_available else None

    def challenge_id_for_turn(self, *, turn_id: str) -> str | None:
        return self.challenge_ids.get(turn_id)


class _FailIfCalledEndpoint:
    def __init__(self) -> None:
        self.calls = 0

    def __getattr__(self, _name):
        self.calls += 1
        raise AssertionError("endpoint must not be called")


class _RecordingTurnSubmitEndpoint:
    def __init__(self, projection) -> None:
        self._projection = projection
        self.submissions: list[dict[str, object]] = []

    def submit_turn(self, **kwargs):
        self.submissions.append(dict(kwargs))
        return self._projection


class _NeverDisconnectedRequest:
    async def is_disconnected(self) -> bool:
        return False


class _CorpusRevisionDisconnectRequest:
    query_params = QueryParams()

    async def is_disconnected(self) -> bool:
        return True


class _DisconnectAfterSnapshotRequest:
    def __init__(self) -> None:
        self._checks = 0

    async def is_disconnected(self) -> bool:
        self._checks += 1
        return self._checks > 1


class _DisconnectAfterChecksRequest:
    def __init__(self, allowed_checks: int) -> None:
        self._allowed_checks = allowed_checks
        self._checks = 0

    async def is_disconnected(self) -> bool:
        self._checks += 1
        return self._checks > self._allowed_checks


if __name__ == "__main__":
    unittest.main()
