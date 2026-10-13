from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import (
    AppAgentSessionEndpoint,
)
from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.app.services.artifacts import import_artifact
from branespace.kernel.domain.agents.sessions.session_turns import (
    new_worker_generation_id,
)
from tests.integration.agents.sessions.http_session_fixtures import (
    AUTHORIZATION,
    PATH,
    PRESENTER_SESSION_ID,
    SHELL_ORIGIN,
    _FailIfCalledEndpoint,
    _RecordingTurnSubmitEndpoint,
    _SequentialControl,
    _Verifier,
    route_app,
)
from tests.support.agents.runs.session_facts import (
    begin_canonical_agent_run,
    finish_canonical_agent_run,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    TEST_COMPUTER_SELECTION_ID,
    configured_service,
)


class HttpDurableAgentSessionTests(unittest.TestCase):
    def test_read_only_submission_receipt_matches_exact_key_provider_and_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, revision = configured_service(Path(tmpdir))
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            client = TestClient(route_app(endpoint))
            created = client.post(
                PATH, headers={**AUTHORIZATION, "Idempotency-Key": "receipt-create"}, json={}
            )
            session_id = created.json()["session"]["session_id"]
            url = f"{PATH}/{session_id}/turn-submission?agent_provider_id=ai.example.agent.default"
            headers = {**AUTHORIZATION, "Idempotency-Key": "original-request"}
            before = client.get(url, headers=headers)
            self.assertEqual(before.json(), {"turn_id": None})
            self.assertEqual(before.headers["cache-control"], "no-store")
            accepted = client.post(
                f"{PATH}/{session_id}/turns",
                headers=headers,
                json={
                    "preset_id": preset_id,
                    "preset_revision": revision,
                    "goal": [{"type": "text", "text": "Original message"}],
                },
            )
            self.assertEqual(accepted.status_code, 202, accepted.text)
            turn_id = accepted.json()["turn"]["turn_id"]
            self.assertEqual(client.get(url, headers=headers).json(), {"turn_id": turn_id})
            self.assertEqual(
                client.get(url, headers={**headers, "Idempotency-Key": "different-request"}).json(),
                {"turn_id": None},
            )
            self.assertEqual(
                client.get(
                    url.replace("ai.example.agent.default", "ai.example.other"), headers=headers
                ).json(),
                {"turn_id": None},
            )
            other = service.create_session(
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="other-session",
            ).session
            self.assertEqual(
                client.get(url.replace(session_id, other.session_id), headers=headers).json(),
                {"turn_id": None},
            )
            self.assertEqual(client.get(url, headers=AUTHORIZATION).status_code, 422)
            denied = TestClient(route_app(endpoint, verifier=_Verifier(False)))
            self.assertEqual(denied.get(url, headers=headers).status_code, 401)
            self.assertIsNone(
                service.submission_turn_id(
                    session_id=session_id,
                    authority_scope="foreign-authority",
                    agent_provider_id="ai.example.agent.default",
                    idempotency_key="original-request",
                )
            )
            self.assertEqual(service.get_session(session_id=session_id).summary.turn_count, 1)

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
                authority_revalidator=lambda _permissions, _scope: None,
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
        self.assertEqual(
            submitted.json()["turn"]["attachments"], [{**selector, "is_first_appearance": True}]
        )
        self.assertTrue(submitted.json()["turn"]["attachment_egress_confirmed"])
        self.assertEqual(
            reopened.json()["turns"][0]["attachments"], [{**selector, "is_first_appearance": True}]
        )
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
            receipt = client.get(
                f"{PATH}/{session_id}/turn-submission",
                params={"agent_provider_id": sequential.agent_provider_id},
                headers={name: headers[name] for name in ("Authorization", "Idempotency-Key")},
            )
            self.assertEqual(receipt.status_code, 200, receipt.text)
            self.assertEqual(receipt.json(), {"turn_id": accepted.json()["turn"]["turn_id"]})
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


if __name__ == "__main__":
    unittest.main()
