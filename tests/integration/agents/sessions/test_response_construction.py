"""Ordinary model inference reaches canonical conversation publication through LOS."""

from __future__ import annotations

import base64
import hmac
import json
import shutil
import tempfile
import time
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
from branespace.app.services.agents.composition_presets import create_agent_run_composition_preset
from branespace.app.services.agents.runs.core import (
    grant_agent_run_model_authority,
    inspect_agent_run_model_authority,
)
from branespace.app.services.agents.runs.core.profile_inspection import inspect_agent_run_by_profile
from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.artifacts import import_artifact
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterBootstrap,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.models.model_inference import MODEL_INFER_REQUEST_SCHEMA_ID
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
)
from tests.integration.agents.runs.invocation import test_external_conversation_history as fixture
from tests.support.agents.sequential.runtime import (
    COMPUTER_PLUGIN_ID,
    RESPONSE_CONSTRUCTION_PLUGIN_ID,
    RESPONSE_CONSTRUCTION_PROVIDER_ID,
    _copy_response_construction_provider,
    _write_computer_plugin,
)
from tests.support.plugins.lifecycle import initialized_home

_ORIGIN = "http://127.0.0.1:5173"
_PATH = "/api/v1/agent-sessions"
_RAW = "Before https://private.example/original after"
_FILTERED = "Before [link removed] after"
_TERMINAL = {"completed", "failed", "cancelled", "outcome_unknown"}


class OrdinaryConversationConstructionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sources = self.root / "plugins"
        self.calls = self.root / "model-calls.jsonl"
        self.filter_failure = self.root / "filter-failure"
        fixture._write_capturing_model_provider(self.sources, call_log=self.calls)
        for directory_name in ("context.compaction", "agentic_engine"):
            plugin_source = fixture.EXTERNAL_PLUGIN_SOURCE_ROOT / directory_name
            staged_plugin = self.sources / directory_name
            staged_plugin.mkdir()
            manifest = json.loads((plugin_source / "plugin.json").read_text())
            for relative in ["plugin.json", *manifest["runtime_artifacts"]]:
                destination = staged_plugin / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(plugin_source / relative, destination)
        model_source = self.sources / "external_history_model" / "external_history_model_runtime.py"
        final = json.dumps(
            {
                "schema_id": "agentic_engine.action.v1",
                "schema_version": 1,
                "action": "final",
                "output": [{"type": "text", "text": _RAW}],
            }
        )
        model_text = (
            model_source.read_text()
            .replace(
                "def handle(request):",
                "def handle(request, context):\n"
                "    if context.model_request_prepared:\n"
                "        context.consume_prepared_model_request(request.payload)",
            )
            .replace(
                "        handler=handle,",
                "        handler=handle,\n        model_request_preparer=prepare,",
            )
            .replace("'captured history'", repr(final))
            .replace(
                repr(MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID),
                f"{MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID!r} "
                "if any(block['type'] == 'artifact' for block in request.payload['input']) "
                f"else {MODEL_INFER_REQUEST_SCHEMA_ID!r}",
            )
            + "\nfrom branespace.plugin_api.model_context import (\n"
            "    ModelContextFacts,\n"
            "    native_request_bytes,\n"
            "    prepared_native_model_request,\n"
            ")\n\n"
            "def prepare(request, context):\n"
            "    return prepared_native_model_request(\n"
            "        core_request=request.payload,\n"
            "        native_request=request.payload,\n"
            "        facts=ModelContextFacts('fixture', 131_072),\n"
            "        input_tokens=len(native_request_bytes(request.payload)),\n"
            "        kind='measured',\n"
            "        method='fixture-native-request',\n"
            "    )\n"
        )
        model_source.write_text(model_text)
        _write_computer_plugin(
            self.sources,
            response_payload={"schema_version": 1, "outcome": "cancelled"},
            call_log_path=self.root / "computer-calls.jsonl",
        )
        _copy_response_construction_provider(self.sources)
        operator = (
            self.sources
            / "provider_public_text_link_filter"
            / "public_text_link_filter_provider.py"
        )
        operator.write_text(
            operator.read_text().replace(
                '    try:\n        payload = object.__getattribute__(request, "payload")',
                f"    from pathlib import Path\n"
                f"    if Path({str(self.filter_failure)!r}).exists():\n"
                '        raise RuntimeError("private filter failure")\n'
                '    try:\n        payload = object.__getattribute__(request, "payload")',
            )
        )
        self.home = initialized_home(self.root)
        activation_roots = (fixture.CORE_PLUGIN_SOURCE_ROOT, self.sources)
        for plugin_id in (
            "ai.branespace.core.models",
            "ai.branespace.core.context_assembly",
            "ai.branespace.core.agent_runtime",
            "ai.branespace.core.computer_resources",
        ):
            install_plugin(
                home=self.home,
                plugin_id=plugin_id,
                plugin_source_roots=activation_roots,
                command_origin="local.cli",
            )
            enable_plugin(
                home=self.home,
                plugin_id=plugin_id,
                command_origin="local.cli",
            )
        for plugin_id in (
            fixture.MODEL_PLUGIN_ID,
            COMPUTER_PLUGIN_ID,
            RESPONSE_CONSTRUCTION_PLUGIN_ID,
            "ai.branespace.context.compaction",
            fixture.EXTERNAL_AGENT_PLUGIN_ID,
        ):
            install_plugin(
                home=self.home,
                plugin_id=plugin_id,
                plugin_source_roots=activation_roots,
                command_origin="local.cli",
            )
            enable_plugin(
                home=self.home,
                plugin_id=plugin_id,
                command_origin="local.cli",
            )
            activated = activate_plugin(
                home=self.home,
                plugin_id=plugin_id,
                plugin_source_roots=activation_roots,
                command_origin="local.cli",
            )
            if not activated.activated:
                raise AssertionError(
                    f"{plugin_id}: {activated.failure_code}: {activated.failure_detail}"
                )
        self.source_roots = (
            fixture.CORE_PLUGIN_SOURCE_ROOT,
            self.sources,
            self.home / "plugins",
        )
        self.app = create_server_app(
            app_home=self.home,
            plugin_source_roots=self.source_roots,
            local_shell_authority_handoff_shell_url=_ORIGIN,
        )
        self.services = self.app.state.services
        self.mounted = self.app.state.plugin_runtime
        self.scope = self.services.local_http_command_authority_verifier.authority_scope
        registry = self.services.web_shell_presenter_bootstrap_command._registry
        self.presenter = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
            shell_origin=_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=self.scope,
            host_generation_id=self.mounted.computer_resources.host_generation_id,
        )
        self.client = self.enterContext(
            TestClient(
                self.app,
                headers={
                    "Authorization": "Bearer "
                    + self.services.local_http_command_authority_verifier._expected_token,
                    "Origin": _ORIGIN,
                    "Branespace-Presenter-Session-Id": self.presenter.presenter_session_id,
                },
            )
        )
        self.service = self.services.agent_session_endpoint._service
        resources = self.mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=()
        )
        self.assertEqual(len(resources), 1)
        selection = (
            self.mounted.computer_resources.resolve_current_selection_id_for_resource_reference(
                resource_reference=resources[0].descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
        )
        companion = create_agent_run_composition_preset(
            home=self.home,
            display_name="Ordinary model companion",
            agent_provider_id=fixture.EXTERNAL_AGENT_PROVIDER_ID,
            agent_provider_plugin_id=fixture.EXTERNAL_AGENT_PLUGIN_ID,
            model_provider_id=fixture.MODEL_PROVIDER_ID,
            model_provider_plugin_id=fixture.MODEL_PLUGIN_ID,
            model_id=fixture.MODEL_ID,
            compaction_provider_id="ai.branespace.context.compaction.default",
            compaction_provider_plugin_id="ai.branespace.context.compaction",
            command_origin="local.cli",
        ).preset
        sequential = create_sequential_agent_run_composition_preset_v5(
            home=self.home,
            display_name="Ordinary model without function tools",
            agent_provider_id=fixture.EXTERNAL_SEQUENTIAL_AGENT_PROVIDER_ID,
            agent_provider_plugin_id=fixture.EXTERNAL_AGENT_PLUGIN_ID,
            model_provider_id=fixture.MODEL_PROVIDER_ID,
            model_provider_plugin_id=fixture.MODEL_PLUGIN_ID,
            model_id=fixture.MODEL_ID,
            compaction_provider_id="ai.branespace.context.compaction.default",
            compaction_provider_plugin_id="ai.branespace.context.compaction",
            memory_mode="disabled",
            memory_plugin_id=None,
            memory_recall_provider_id=None,
            memory_observe_provider_id=None,
            memory_scope_id=None,
            computer_selection_id=selection,
            image_generation_provider_id=None,
            image_generation_provider_plugin_id=None,
            image_generation_model_id=None,
            web_search_provider_id=None,
            web_search_provider_plugin_id=None,
            web_search_model_id=None,
            command_origin="local.cli",
        ).preset
        for profile in (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        ):
            authority_kwargs = dict(
                storage_provider=self.mounted.loading_result._publication_metadata.storage_provider,
                home=self.home,
                runtime_snapshot=self.mounted,
                plugin_source_roots=self.source_roots,
                command_origin="local.http",
                agent_provider_id=fixture.EXTERNAL_SEQUENTIAL_AGENT_PROVIDER_ID,
                expected_agent_provider_plugin_id=fixture.EXTERNAL_AGENT_PLUGIN_ID,
                conversation_authority_agent_provider_id=fixture.EXTERNAL_AGENT_PROVIDER_ID,
                expected_conversation_authority_agent_provider_plugin_id=fixture.EXTERNAL_AGENT_PLUGIN_ID,
                model_provider_id=fixture.MODEL_PROVIDER_ID,
                expected_model_provider_plugin_id=fixture.MODEL_PLUGIN_ID,
                model_id=fixture.MODEL_ID,
                execution_profile=profile,
                preset_id=sequential.preset_id,
                expected_preset_revision=sequential.revision,
            )
            reviewed = inspect_agent_run_model_authority(**authority_kwargs)
            compaction_digest = next(
                item.authority_scope_digest
                for item in reviewed.required_grants
                if item.kind == "context_compaction"
            )
            granted = grant_agent_run_model_authority(
                **authority_kwargs,
                actor_id="local.node.operator",
                expected_compaction_scope_digest=compaction_digest,
            )
            self.assertTrue(granted.conjunction_active, granted)
        self.body = {
            "preset_id": companion.preset_id,
            "preset_revision": companion.revision,
            "sequential_preset_id": sequential.preset_id,
            "sequential_preset_revision": sequential.revision,
            "model_id": None,
            "goal": [{"type": "text", "text": "Give a brief answer."}],
        }

    def submit(self, operators, *, contextual=False):
        created = self.client.post(_PATH, headers={"Idempotency-Key": str(uuid4())}, json={})
        self.assertEqual(created.status_code, 201, created.text)
        session_id = created.json()["session"]["session_id"]
        body = self.body | {
            "run_defaults": {
                "computer_allowance": 1,
                "delegation_lifetime_seconds": 600,
                "response_operators": operators,
            }
        }
        if contextual:
            artifact = import_artifact(
                home=self.home,
                plugin_source_roots=self.source_roots,
                content=b"Small contextual input.",
                display_name="context.txt",
                media_type="text/plain",
                command_origin="local.cli",
            )
            body.update(
                attachments=[
                    {
                        "position": 1,
                        "artifact_id": artifact.artifact_id,
                        "artifact_version_id": artifact.version_id,
                        "content_object_id": artifact.content_object_id,
                        "display_name": artifact.display_name,
                        "media_type": artifact.media_type,
                        "size_bytes": artifact.content_size_bytes,
                    }
                ],
                attachment_egress_confirmed=True,
            )
        key = str(uuid4())
        accepted = self.client.post(
            f"{_PATH}/{session_id}/turns", headers={"Idempotency-Key": key}, json=body
        )
        self.assertEqual(accepted.status_code, 202, accepted.text)
        return accepted.json()["turn"], body, key

    def wait(self, callback, predicate):
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            value = callback()
            if predicate(value):
                return value
            time.sleep(0.02)
        self.fail(f"Conversation transition did not complete: {value!r}")

    def terminal(self, turn):
        return self.wait(
            lambda: self.service.get_turn(session_id=turn["session_id"], turn_id=turn["turn_id"]),
            lambda value: value.state in _TERMINAL,
        )

    def review(self, turn):
        path = f"{_PATH}/{turn['session_id']}/turns/{turn['turn_id']}/response-construction"

        def read():
            result = self.client.get(path)
            self.assertEqual(result.status_code, 200, result.text)
            return result.json()

        value = self.wait(read, lambda item: item["state"] in {"prepared", "finished"})
        if value["state"] != "prepared":
            self.fail(f"Response-filter review was not prepared: {self.terminal(turn)!r}")
        return path, value["review"]

    def decide(self, path, plan, decision="approve"):
        unsigned = {
            "schema_id": "agent.run.web_shell_presenter_proof.v1",
            "schema_version": 1,
            "presenter_session_id": self.presenter.presenter_session_id,
            "target_kind": "run_plan",
            "target_id": plan["challenge_id"],
            "decision": decision,
            "target_commitment": plan["plan_commitment"],
            "fingerprint": plan["fingerprint"],
            "actor_id": plan["actor_id"],
            "authority_scope": plan["authority_scope"],
            "shell_origin": plan["shell_origin"],
            "presenter_nonce": plan["presenter_nonce"],
            "issued_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expires_at": plan["expires_at"],
        }
        key = base64.urlsafe_b64decode(self.presenter.presenter_session_key + "=")
        proof = unsigned | {
            "mac": "hmac-sha256:" + hmac.digest(key, canonical_json_bytes(unsigned), "sha256").hex()
        }
        response = self.client.post(path + "/decisions", json={"presenter_proof": proof})
        self.assertEqual(response.status_code, 200, response.text)

    def test_plain_empty_and_selected_filters_use_the_same_ordinary_model(self):
        for operators, expected, contextual in (
            (None, _RAW, False),
            ([], _RAW, False),
            ([RESPONSE_CONSTRUCTION_PROVIDER_ID], _FILTERED, False),
            ([RESPONSE_CONSTRUCTION_PROVIDER_ID], _FILTERED, True),
        ):
            with self.subTest(operators=operators, contextual=contextual):
                turn, body, key = self.submit(operators, contextual=contextual)
                if operators is not None:
                    path, plan = self.review(turn)
                    self.assertEqual(len(plan["construction_display"]["stages"]), len(operators))
                    self.decide(path, plan)
                terminal = self.terminal(turn)
                self.assertEqual(terminal.state, "completed", terminal)
                self.assertEqual(terminal.output_text_blocks, (expected,))
                self.assertIsNone(terminal.output_content_error)
                duplicate = self.client.post(
                    f"{_PATH}/{turn['session_id']}/turns",
                    headers={"Idempotency-Key": key},
                    json=body,
                )
                self.assertEqual(duplicate.status_code, 202, duplicate.text)
                self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(len(self.calls.read_text().splitlines()), 4)
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            events = SQLiteEventStore(connection).list_events()
        constructed = [
            event
            for event in events
            if event.event_type == "kernel.conversation.turn.response_constructed"
        ]
        self.assertEqual(len(constructed), 3)
        self.assertNotIn(
            _RAW, json.dumps([dict(item.payload) for item in constructed], default=str)
        )

    def test_filter_failure_withholds_raw_answer_and_preserves_completed_run(self):
        self.filter_failure.touch()
        turn, _, _ = self.submit([RESPONSE_CONSTRUCTION_PROVIDER_ID])
        path, plan = self.review(turn)
        self.decide(path, plan)
        terminal = self.terminal(turn)
        self.assertEqual(terminal.state, "failed", terminal)
        self.assertIsNone(terminal.output_message_id)
        inspected = inspect_agent_run_by_profile(
            self.home,
            terminal.job_id,
            storage_provider=self.mounted.loading_result._publication_metadata.storage_provider,
        )
        self.assertEqual(inspected.sequential_inspection.classification, "completed")
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        hub = self.services.agent_session_endpoint._worker._activity_hub
        activity = hub.snapshot(session_id=turn["session_id"], after_by_turn={})
        self.assertNotIn(_RAW, repr(activity))

    def test_declining_filter_review_runs_no_inference_and_retry_never_replays(self):
        turn, body, key = self.submit([RESPONSE_CONSTRUCTION_PROVIDER_ID])
        path, plan = self.review(turn)
        self.assertFalse(self.calls.exists())
        self.decide(path, plan, "deny")
        terminal = self.terminal(turn)
        self.assertEqual(terminal.state, "failed", terminal)
        self.assertIsNone(terminal.output_message_id)
        duplicate = self.client.post(
            f"{_PATH}/{turn['session_id']}/turns",
            headers={"Idempotency-Key": key},
            json=body,
        )
        self.assertEqual(duplicate.status_code, 202, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertFalse(self.calls.exists())

    def test_cancelling_pending_filter_review_prevents_inference_and_output(self):
        turn, _, _ = self.submit([RESPONSE_CONSTRUCTION_PROVIDER_ID])
        path, _ = self.review(turn)
        cancelled = self.client.post(
            f"{_PATH}/{turn['session_id']}/turns/{turn['turn_id']}/cancel",
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(cancelled.status_code, 202, cancelled.text)
        terminal = self.terminal(turn)
        self.assertEqual(terminal.state, "cancelled", terminal)
        self.assertIsNone(terminal.output_message_id)
        self.assertFalse(self.calls.exists())
        review = self.client.get(path)
        self.assertEqual(review.status_code, 200, review.text)
        self.assertEqual(review.json()["state"], "finished")

    def test_presenter_revocation_before_publication_settles_and_keeps_worker_alive(self):
        self._revoke_at_publication(shutdown=False)

    def test_shutdown_during_publication_settles_before_worker_stops(self):
        self._revoke_at_publication(shutdown=True)

    def _revoke_at_publication(self, *, shutdown):
        registry = self.services.web_shell_presenter_bootstrap_command._registry
        worker = self.services.agent_session_endpoint._worker
        original = self.service.complete_sequential_turn
        entered, release = Event(), Event()
        publication = {}

        def pause_before_publication(**kwargs):
            publication.update(kwargs)
            entered.set()
            if shutdown:
                if not release.wait(timeout=10):
                    raise AssertionError("Shutdown did not release publication.")
            else:
                registry.close()
            return original(**kwargs)

        with (
            patch.object(
                self.service, "complete_sequential_turn", side_effect=pause_before_publication
            ),
            self.assertLogs(
                "branespace.app.server.features.agents.agent_sessions.composition", level="ERROR"
            ) as logged,
        ):
            turn, body, key = self.submit([RESPONSE_CONSTRUCTION_PROVIDER_ID])
            path, plan = self.review(turn)
            self.decide(path, plan)
            self.wait(entered.is_set, bool)
            if shutdown:
                try:
                    stopping = self.client.portal.start_task_soon(
                        self.services.lifespan_startup_service.stop
                    )
                    self.wait(
                        lambda: registry.resolve_session(
                            presenter_session_id=self.presenter.presenter_session_id,
                            shell_origin=_ORIGIN,
                            actor_id="local.node.operator",
                            authority_scope=self.scope,
                            host_generation_id=self.mounted.computer_resources.host_generation_id,
                        ),
                        lambda presenter: presenter is None,
                    )
                finally:
                    release.set()
                stopping.result(timeout=10)
                reopened = AgentSessionService(
                    app_home=self.home,
                    plugin_source_roots=self.source_roots,
                )
                self.addCleanup(reopened.close)
                reopened_storage = reopened._execution.provider
                terminal = reopened.get_turn(session_id=turn["session_id"], turn_id=turn["turn_id"])
            else:
                reopened_storage = (
                    self.mounted.loading_result._publication_metadata.storage_provider
                )
                terminal = self.terminal(turn)

        self.assertEqual(terminal.state, "failed", terminal)
        self.assertEqual(len(logged.output), 1)
        self.assertNotIn(_RAW, repr(logged.output))
        self.assertEqual(terminal.reason_code, "sequential_turn_publication_failed")
        self.assertIsNone(terminal.output_message_id)
        self.assertEqual(terminal.output_artifacts, ())
        inspected = inspect_agent_run_by_profile(
            self.home,
            publication["response_payload"]["job_id"],
            storage_provider=reopened_storage,
        )
        self.assertEqual(inspected.sequential_inspection.classification, "completed")
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        activity = worker._activity_hub.snapshot(session_id=turn["session_id"], after_by_turn={})
        self.assertNotIn(_RAW, repr(activity))
        if shutdown:
            self.assertTrue(worker._task.done())
            self.assertIsNone(worker._task.exception())
        else:
            self.assertFalse(worker._task.done())
            duplicate = self.client.post(
                f"{_PATH}/{turn['session_id']}/turns",
                headers={"Idempotency-Key": key},
                json=body,
            )
            self.assertEqual(duplicate.status_code, 202, duplicate.text)
            self.assertTrue(duplicate.json()["duplicate"])
            self.assertEqual(len(self.calls.read_text().splitlines()), 1)
