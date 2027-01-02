"""Real HTTP function-tool workflow plus rejection-before-input boundary checks."""

from __future__ import annotations

import base64
import hashlib
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.application.lifespan import AppServerLifespan
from branespace.app.server.features.agents.agent_runs.function_tool_inspection import (
    AppFunctionToolInspectionEndpoint,
)
from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.services.artifacts import import_artifact
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.agents.agent_sessions import function_tool_routes as routes
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpointConflict,
    FunctionToolWebEndpointUnavailable,
)
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_schemas import (
    FunctionToolApprovalResponse,
)
from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionTurnSubmissionResponse,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as endpoint_fixture,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import AUTHORIZATION
from tests.support.http.agent_presets import services
from tests.support.http.fakes import FakeAuthorityVerifier
from tests.support.substrate.home import sqlite_storage_provider
from tests.system.computer.executions import lifespan_fixtures as lifespan_fixture


class FunctionToolWebHttpWorkerTests(endpoint_fixture.FunctionToolHostedWebEndpointTests):
    """Run the same worker scenario through the actual ASGI surface and schemas."""

    expect_answer_snapshot = True

    def test_profile_reads_and_next_turn_survive_live_managed_skill_changes(self):
        from branespace.app.services.agents.sequential_presets.function_tool_choices import (
            query_function_tool_composition_choices,
        )
        from branespace.app.services.extensions.management.lifecycle import (
            disable_plugin,
            enable_plugin,
            uninstall_plugin,
        )
        from branespace.app.services.extensions.management.skills.commands import (
            install_skill_package,
        )
        from branespace.app.services.extensions.management.skills.packages import new_skill_document

        profile = self.f.roles.profile
        selected = dict(
            home=self.h.home,
            storage_provider=sqlite_storage_provider(self.h.home),
            command_origin="local.http",
            actor_id=None,
        )

        def choices():
            result = query_function_tool_composition_choices(
                home=self.h.home,
                roots=profile.source_roots,
                mounted=profile.mounted_runtime,
                execution_profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
                model_contract_id="model.infer.contextual_tools.v1",
            )
            return result.host_generation_id

        generation = choices()
        document = new_skill_document(
            name="review", description="Review", instructions="Review text."
        )
        created = install_skill_package(
            **selected, roots=profile.source_roots, files={"review/SKILL.md": document}
        )
        self.assertEqual(choices(), generation)
        edited = install_skill_package(
            **selected,
            roots=profile.source_roots,
            files={"review/SKILL.md": document.replace(b"text.", b"documents.")},
            plugin_id=created["plugin_id"],
            expected_manifest_digest=created["manifest_digest"],
        )
        self.assertNotEqual(
            created["runtime_artifact_revision"], edited["runtime_artifact_revision"]
        )
        self.assertEqual(choices(), generation)
        imported = install_skill_package(
            **selected,
            roots=profile.source_roots,
            files={
                "guide/SKILL.md": document.replace(b"review", b"guide"),
                "guide/notes.md": b"Notes",
            },
        )
        self.assertEqual(choices(), generation)
        for change in (disable_plugin, enable_plugin, uninstall_plugin):
            result = change(
                **selected,
                plugin_source_roots=(*profile.source_roots, self.h.home / "plugins"),
                plugin_id=imported["plugin_id"],
            )
            self.assertEqual(result.managed_skill_manifest_digest, imported["manifest_digest"])
            self.assertEqual(choices(), generation)
        self.exercise_hosted_tool_worker(retire=False, remember_scope="request")

    def test_timer_send_preparation_uses_real_profile_and_catalog_http_routes(self):
        from types import SimpleNamespace

        from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
            AppFunctionToolPresetEndpoint,
        )
        from tests.support.agents.performance.preparation import prepare_send

        profile = self.f.roles.profile
        endpoint = AppFunctionToolPresetEndpoint(
            storage_provider=profile.agent.generation._publication_metadata.storage_provider,
            app_home=self.h.home,
            plugin_source_roots=profile.source_roots,
            mounted_runtime=profile.mounted_runtime,
            presenter_registry=self.f.registry,
            shell_origin=self.surface["shell_origin"],
        )
        self.addCleanup(endpoint.close)
        client = self.enterContext(
            TestClient(
                create_asgi_app(
                    services=replace(
                        services(
                            endpoint,
                            verifier=FakeAuthorityVerifier(
                                authority_scope=self.surface["authority_scope"],
                            ),
                        ),
                        remote_tool_endpoint=endpoint.remote_tools,
                    )
                )
            )
        )
        metadata = dict(
            scenarios=dict(
                tool_preset_id=profile.record.preset_id, tool_revision=profile.record.revision
            )
        )
        prepare_send(
            SimpleNamespace(client=client),
            metadata,
            scenario="fixed_tools",
            headers=AUTHORIZATION | {"Idempotency-Key": "queued-turn-key"},
        )

    def setUp(self, *, with_memory=False, tool_names=("first", "second")):
        super().setUp(with_memory=with_memory, tool_names=tool_names)
        self.client = TestClient(
            create_asgi_app(
                services=replace(
                    services(
                        None,
                        verifier=FakeAuthorityVerifier(
                            authority_scope=self.surface["authority_scope"]
                        ),
                    ),
                    function_tool_web_endpoint=self.endpoint,
                    function_tool_inspection_endpoint=AppFunctionToolInspectionEndpoint(
                        storage_provider=sqlite_storage_provider(self.h.home), app_home=self.h.home
                    ),
                    agent_session_endpoint=AppAgentSessionEndpoint(
                        service=self.f.f.sessions, worker=None, function_tool_control=self.endpoint
                    ),
                )
            )
        )
        self.addCleanup(self.client.close)
        self.endpoint = _HttpControls(self, self.client)

    def test_hosted_endpoint_completes_the_real_model_tool_model_worker_flow(self):
        read = self.endpoint.tool_approval

        def negotiated_review(**query):
            modern = read(**query)
            legacy = read(**(query | {"wait_ms": 0}), request_scope=False)
            group = read(**(query | {"wait_ms": 0}), request_scope="connection")
            conversation = read(**(query | {"wait_ms": 0}), request_scope="conversation")
            self.assertIn("request_connection", group["remember_scopes"])
            self.assertEqual(
                set(conversation["remember_scopes"]),
                {*group["remember_scopes"], "conversation_connection"},
            )
            self.assertIn("Allow all for this conversation", conversation["rendering"])
            # Every client verifies the same signed, printable bytes.
            self.assertRegex(group["rendering"], r"\A[\t\r\n\x20-\x7e]+\Z")
            for record in (legacy, modern, group):
                self.assertNotIn("conversation_connection", record["remember_scopes"])
                self.assertEqual(record["approval_id"], conversation["approval_id"])
                self.assertEqual(record["rendering"], conversation["rendering"])
            for character in ("—", "\x1b", "\u202e"):
                with self.subTest(character=ascii(character)):
                    invalid = group["rendering"] + character
                    digest = "sha256:" + hashlib.sha256(invalid.encode()).hexdigest()
                    with self.assertRaises(ValidationError) as caught:
                        FunctionToolApprovalResponse.model_validate(
                            group
                            | {
                                "rendering": invalid,
                                "approval": group["approval"]
                                | {"trusted_rendering_digest": digest},
                            }
                        )
                    self.assertEqual(caught.exception.errors()[0]["loc"], ("rendering",))
            self.assertEqual(legacy["remember_scopes"], ["conversation", "profile"])
            self.assertEqual(modern["remember_scopes"], ["request", *legacy["remember_scopes"]])
            return modern

        with patch.object(self.endpoint, "tool_approval", negotiated_review):
            self.exercise_hosted_tool_worker(retire=False, remember_scope="request")
        completed = self.f.f.sessions.get_session(session_id=self.f.f.session_id).turns[-1]
        activity = self.activity_hub.snapshot(session_id=self.f.f.session_id, after_by_turn={})
        expected = [
            ("status", "core", {"message": "Inspecting the selected tool."}),
            ("reasoning_summary", "agent", {"summary": "Checking the result."}),
        ]
        if self.expect_answer_snapshot:
            expected.append(
                (
                    "output_text_snapshot",
                    "core",
                    {"text_blocks": list(completed.output_text_blocks)},
                )
            )
        context = [item for item in activity if item.kind == "context_compaction"]
        self.assertEqual(
            [item.payload["phase"] for item in context],
            ["measuring", "completed", "measuring", "completed"],
        )
        for measuring, completed in (context[:2], context[2:]):
            self.assertEqual((measuring.source_class, completed.source_class), ("core", "core"))
            self.assertEqual(measuring.payload["operation_id"], completed.payload["operation_id"])
            self.assertEqual(completed.payload["count_kind"], "measured")
            self.assertGreater(completed.payload["input_tokens"], 0)
            self.assertEqual(
                completed.payload["prepared_tokens"], completed.payload["input_tokens"]
            )
            self.assertGreater(completed.payload["revision"], measuring.payload["revision"])
        self.assertNotEqual(context[0].payload["operation_id"], context[2].payload["operation_id"])
        self.assertEqual(
            [
                (item.kind, item.source_class, to_json_compatible(item.payload))
                for item in activity
                if item.kind != "context_compaction"
            ],
            expected,
        )
        self.assertEqual([item.sequence for item in activity], list(range(1, len(activity) + 1)))
        self.assertTrue(
            all(
                (item.session_id, item.turn_id) == (self.f.f.session_id, completed.turn_id)
                for item in activity
            )
        )
        # Retiring all transient approval custody does not retire durable history.
        self.f.registry.close()
        path = f"/api/v1/agent-sessions/{self.f.f.session_id}"
        response = self.client.get(path, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        turn = response.json()["turns"][-1]
        self.assertEqual(
            turn["execution_profile"], self.f.roles.profile.record.document.execution_profile
        )
        receipts = self.client.get(
            f"{path}/turns/{turn['turn_id']}/tool-receipts?page_limit=1",
            headers=AUTHORIZATION,
        )
        self.assertEqual(receipts.status_code, 200, receipts.text)
        self.assertEqual(receipts.headers.get("cache-control"), "no-store")
        page = receipts.json()
        self.assertEqual(page["execution_profile"], turn["execution_profile"])
        self.assertEqual((page["state"], page["known_attempt_count"]), ("completed", 1))
        self.assertEqual(page["known_unsuccessful_count"], 0)
        self.assertEqual(page["items"][0]["settlement"], "succeeded")
        self.assertEqual(page["items"][0]["effect_certainty"], "confirmed")
        self.assertNotIn("hosted Web argument", receipts.text)
        self.assertNotIn("hosted Web result", receipts.text)

    def test_denied_and_disabled_proposals_remain_readable_when_live_packages_change(self):
        self.exercise_hosted_tool_worker(retire=False, tool_decision="deny", expected_model_calls=3)
        session_id = self.f.f.session_id
        turn = self.f.f.sessions.get_session(session_id=session_id).turns[-1]
        with patch(
            "branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata."
            "agent_run_sequential_contract_digest",
            return_value="sha256:" + "f" * 64,
        ):
            response = self.client.get(
                f"/api/v1/agent-sessions/{session_id}/turns/{turn.turn_id}/tool-receipts",
                headers=AUTHORIZATION,
            )
        self.assertEqual(response.status_code, 200)
        page = response.json()
        self.assertEqual((page["known_attempt_count"], page["known_unsuccessful_count"]), (2, 2))
        denied, disabled = page["items"]
        self.assertNotEqual(denied["attempt_id"], disabled["attempt_id"])
        for receipt in (denied, disabled):
            self.assertIsNone(receipt["move_id"])
            self.assertIsNone(receipt["settled_at"])
        self.assertEqual(
            (
                denied["reason_code"],
                denied["effect_certainty"],
                denied["recovery"],
                denied["next_action"],
            ),
            ("approval_denied", "no_effect", "user_action_required", "review_authorization"),
        )
        self.assertEqual(disabled["next_action"], "review_tool_settings")

    def test_activity_observer_failure_keeps_the_same_http_turn_and_effect_counts(self):
        with patch.object(
            self.activity_hub,
            "publish",
            side_effect=RuntimeError("fixture_activity_observer_failed"),
        ) as publish:
            self.exercise_hosted_tool_worker(retire=False)
        self.assertEqual(publish.call_count, 7)
        completed = self.f.f.sessions.get_session(session_id=self.f.f.session_id).turns[-1]
        self.assertEqual(
            [
                (call.kwargs["session_id"], call.kwargs["turn_id"])
                for call in publish.call_args_list
            ],
            [(self.f.f.session_id, completed.turn_id)] * 7,
        )
        self.assertEqual(
            [call.kwargs["kind"] for call in publish.call_args_list],
            ["status", "reasoning_summary", *(["context_compaction"] * 4), "output_text_snapshot"],
        )
        self.assertEqual(
            self.activity_hub.snapshot(session_id=self.f.f.session_id, after_by_turn={}), ()
        )

    def test_retiring_exact_tool_presenter_invalidates_pending_approval_without_dispatch(self):
        self.exercise_hosted_tool_worker(retire=True)
        session_id = self.f.f.session_id
        turn = self.f.f.sessions.get_session(session_id=session_id).turns[-1]
        response = self.client.get(
            f"/api/v1/agent-sessions/{session_id}/turns/{turn.turn_id}/tool-receipts",
            headers=AUTHORIZATION,
        )
        self.assertEqual(response.status_code, 200, response.text)
        page = response.json()
        self.assertTrue(page["completed_with_tool_limitations"])
        self.assertEqual(page["known_unsuccessful_count"], 1)
        self.assertEqual(page["items"][0]["effect_certainty"], "no_effect")
        self.assertEqual(page["items"][0]["settlement"], "failed")
        self.assertEqual(page["items"][0]["reason_code"], "presenter_unavailable")
        self.assertIsNone(page["items"][0]["move_id"])


class FunctionToolWebAttachmentTests(unittest.TestCase):
    def test_actual_http_turn_preserves_imported_attachment_through_mcp_and_model(self):
        fixture = FunctionToolWebHttpWorkerTests()
        fixture.addCleanup = self.addCleanup
        original = profile_fixture.FunctionToolProfilePreparationTests.harness
        with patch.object(
            profile_fixture.FunctionToolProfilePreparationTests,
            "harness",
            lambda owner, **options: original(
                owner, **(options | {"profile": CONTEXTUAL_FUNCTION_TOOLS_PROFILE})
            ),
        ):
            fixture.setUp()
        content = b"Synthetic HTTP attachment with an exact retained version."
        imported = import_artifact(
            home=fixture.h.home,
            plugin_source_roots=fixture.f.roles.profile.source_roots,
            content=content,
            display_name="http-context.txt",
            media_type="text/plain",
            command_origin="local.cli",
            actor_id="local.node.operator",
        )
        attachment = dict(
            position=1,
            artifact_id=imported.artifact_id,
            artifact_version_id=imported.version_id,
            content_object_id=imported.content_object_id,
            display_name=imported.display_name,
            media_type=imported.media_type,
            size_bytes=imported.content_size_bytes,
        )
        submit = fixture.submit
        fixture.submit = lambda **changes: submit(
            attachments=(attachment,), attachment_egress_confirmed=True, **changes
        )
        fixture.exercise_hosted_tool_worker(retire=False)
        self.assertEqual(len(fixture.h.requests()), 2)
        for request in fixture.h.requests():
            selected = [item for item in request["input"] if item["type"] == "artifact"]
            self.assertEqual(len(selected), 1)
            self.assertEqual(selected[0]["artifact_version_id"], imported.version_id)
            self.assertEqual(base64.b64decode(selected[0]["data"]), content)


class _HttpControls:
    def __init__(self, case, client):
        self.case, self.client = case, client

    def submit(self, **command):
        headers = self.headers(command, mutation=True)
        session = command.pop("session_id")
        command["goal"] = [{"type": "text", "text": text} for text in command.pop("text_blocks")]
        value = self.request(
            "POST",
            f"/api/v1/agent-sessions/{session}/function-tool-turns",
            headers=headers,
            json=command,
        )
        return AgentSessionTurnSubmissionResponse.model_validate(value)

    def initial(self, **query):
        headers = self.headers(query)
        session, turn = query.pop("session_id"), query.pop("turn_id")
        return self.request(
            "GET",
            f"/api/v1/agent-sessions/{session}/function-tool-turns/{turn}/initial-consent",
            headers=headers,
            params=query,
        )

    def decide_initial(self, **command):
        headers = self.headers(command, mutation=True)
        session, turn = command.pop("session_id"), command.pop("turn_id")
        challenge, decision = command.pop("challenge_id"), command.pop("decision")
        return self.request(
            "POST",
            f"/api/v1/agent-sessions/{session}/function-tool-turns/{turn}/initial-consent/{challenge}/{decision}",
            headers=headers,
            json=command,
        )

    def tool_session(self, **command):
        headers = self.headers(command, mutation=True)
        job = command.pop("job_id")
        return self.request(
            "POST",
            f"/api/v1/agent-runs/{job}/function-tool-operation-approval/presenter-session",
            headers=headers,
            json=command,
        )

    def retire_tool_session(self, **command):
        headers = self.headers(command, mutation=True)
        job = command.pop("job_id")
        child = command.pop("tool_presenter_session_id")
        self.case.assertEqual(command, {})
        return self.request(
            "DELETE",
            f"/api/v1/agent-runs/{job}/function-tool-operation-approval/presenter-session/{child}",
            headers=headers,
        )

    def tool_approval(self, *, request_scope=True, **query):
        headers = self.headers(query)
        if request_scope:
            profile = {
                True: "request-approval",
                "connection": "request-domain-approval",
                "conversation": "conversation-domain-approval",
            }[request_scope]
            headers["Accept"] = f"application/json; profile={profile}"
        job = query.pop("job_id")
        return self.request(
            "GET",
            f"/api/v1/agent-runs/{job}/function-tool-operation-approval",
            headers=headers,
            params=query,
        )

    def decide_tool(self, **command):
        headers = self.headers(command, mutation=True)
        job, approval, decision = (
            command.pop("job_id"),
            command.pop("approval_id"),
            command.pop("decision"),
        )
        return self.request(
            "POST",
            f"/api/v1/agent-runs/{job}/function-tool-operation-approval/{approval}/{decision}",
            headers=headers,
            json=command,
        )

    def headers(self, command, *, mutation=False):
        command.pop("authority_scope")
        origin = command.pop("shell_origin")
        headers = dict(
            AUTHORIZATION,
            **{"Branespace-Presenter-Session-Id": command.pop("presenter_session_id")},
        )
        if mutation:
            headers["Origin"] = origin
        if "idempotency_key" in command:
            headers["Idempotency-Key"] = command.pop("idempotency_key")
        return headers

    def request(self, method, path, **values):
        # A long-poll budget can end before the owner publishes another revision.
        # Continue only read observations; never replay a submission or decision.
        for _ in range(4):
            response = self.client.request(method, path, **values)
            self.case.assertEqual(response.headers.get("cache-control"), "no-store")
            if response.status_code == 409:
                raise FunctionToolWebEndpointConflict()
            if response.status_code == 503:
                raise FunctionToolWebEndpointUnavailable()
            self.case.assertIn(response.status_code, (200, 202), response.text)
            result = response.json()
            query = values.get("params", {})
            if not (
                method == "GET"
                and query.get("wait_ms", 0) > 0
                and (
                    path.endswith("/function-tool-operation-approval")
                    and result.get("state") == "idle"
                    or path.endswith("/initial-consent")
                    and query.get("after_revision", 0) > 0
                    and result.get("revision", 0) <= query["after_revision"]
                    and result.get("state") in ("preparing", "prepared", "running")
                )
            ):
                break
        return result


class _BoundaryEndpoint:
    def __init__(self):
        self.calls = []
        self.revoked = False

    def require_surface(self, **surface):
        self.calls.append("surface")
        if self.revoked:
            raise FunctionToolWebEndpointUnavailable()
        return surface

    def __getattr__(self, name):
        def unavailable(**inputs):
            self.calls.append(name)
            raise AssertionError("An invalid request reached the application command.")

        return unavailable


class FunctionToolWebHttpBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = _BoundaryEndpoint()
        self.verifier = FakeAuthorityVerifier()
        self.client = TestClient(
            create_asgi_app(
                services=replace(
                    services(None, verifier=self.verifier), function_tool_web_endpoint=self.endpoint
                )
            )
        )
        self.addCleanup(self.client.close)
        self.session, self.turn, self.job, self.approval = (str(uuid4()) for _ in range(4))
        self.headers = dict(
            AUTHORIZATION,
            **{
                "Origin": "http://127.0.0.1:18873",
                "Branespace-Presenter-Session-Id": str(uuid4()),
                "Idempotency-Key": str(uuid4()),
            },
        )
        self.turn_path = f"/api/v1/agent-sessions/{self.session}/function-tool-turns"
        self.initial_path = f"{self.turn_path}/{self.turn}/initial-consent"
        self.tool_path = f"/api/v1/agent-runs/{self.job}/function-tool-operation-approval"

    def test_direct_function_tool_submission_delivers_the_app_grant_to_its_owner(self):
        grant = str(uuid4())
        body = dict(
            preset_id="preset_" + "a" * 32,
            expected_revision="rev_" + "b" * 32,
            goal=[dict(type="text", text="Preview a change")],
            computer_allowance=1,
            delegation_lifetime_seconds=60,
            app_document_grant=grant,
        )
        with patch.object(
            self.endpoint, "submit", side_effect=FunctionToolWebEndpointConflict
        ) as submit:
            result = self.client.post(self.turn_path, json=body, headers=self.headers)
        self.assertEqual(result.status_code, 409, result.text)
        self.assertEqual(submit.call_args.kwargs["app_document_grant"], grant)

    def test_authority_origin_and_presenter_loss_reject_before_reading_command_bodies(self):
        commands = (
            self.turn_path,
            f"{self.initial_path}/{self.approval}/approve",
            f"{self.tool_path}/presenter-session",
            f"{self.tool_path}/{self.approval}/deny",
            f"/api/v1/agent-runs/{self.job}/computer-artifact-approvals/{self.approval}/decisions",
        )
        with patch.object(
            routes, "parse_bounded_json_body", side_effect=AssertionError("body read")
        ) as body:
            for failure in ("authority", "origin", "presenter", "revoked"):
                for path in commands:
                    with self.subTest(failure=failure, path=path):
                        self.verifier.allowed = failure != "authority"
                        self.endpoint.revoked = failure == "revoked"
                        headers = dict(self.headers)
                        if failure == "origin":
                            headers.pop("Origin")
                        if failure == "presenter":
                            headers.pop("Branespace-Presenter-Session-Id")
                        response = self.client.post(
                            path, headers=headers, content="invalid private body"
                        )
                        self.assertIn(response.status_code, (401, 422, 503))
                        self.assertEqual(response.headers.get("cache-control"), "no-store")
                        self.assertNotIn("private", response.text)
            body.assert_not_called()
        self.assertEqual(set(self.endpoint.calls), {"surface"})

    def test_duplicate_unbounded_and_foreign_controls_never_reach_the_owner(self):
        for query in (
            "after_revision=0&after_revision=1",
            "after_revision=-1",
            "wait_ms=30001",
            "wait_ms=true",
            "after_revision=9223372036854775808",
            "run_id=foreign",
        ):
            with self.subTest(query=query):
                response = self.client.get(self.initial_path + "?" + query, headers=self.headers)
                self.assertEqual(response.status_code, 422, response.text)
        for content, expected in (
            ('{"approved":true}', 422),
            ('{"preset_id":"a","preset_id":"b"}', 400),
            ("x" * 2_000_001, 413),
        ):
            response = self.client.post(self.turn_path, headers=self.headers, content=content)
            self.assertEqual(response.status_code, expected, response.text)
        self.assertEqual(set(self.endpoint.calls), {"surface"})


class FunctionToolWebShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def test_unsettled_host_prevents_catalog_and_presenter_teardown_until_retry(self):
        events = []

        def close_runs():
            events.append("runs.close")
            if events.count("runs.close") == 1:
                raise FunctionToolWebEndpointUnavailable()

        lifespan = AppServerLifespan(
            mounted_runtime=lifespan_fixture._LifecycleRuntime(events),
            memory_wake_worker=None,
            computer_executions=lifespan_fixture._LifecycleComputerExecution(events),
            function_tool_runs_close=close_runs,
            function_tool_presets_close=lambda: events.append("catalog.close"),
        )
        await lifespan.start()
        with self.assertRaises(FunctionToolWebEndpointUnavailable):
            await lifespan.stop()
        self.assertNotIn("catalog.close", events)
        self.assertNotIn("runtime.stop", events)
        await lifespan.stop()
        await lifespan.stop()
        self.assertEqual(events.count("runs.close"), 2)
        self.assertEqual(events.count("catalog.close"), 1)
        self.assertLess(events.index("runs.close"), events.index("catalog.close"))
        self.assertLess(events.index("catalog.close"), events.index("runtime.stop"))
