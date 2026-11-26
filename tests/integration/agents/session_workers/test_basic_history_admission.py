from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from branespace.app.server.features.agents.agent_runs.composition import AppAgentRunCommand
from branespace.app.server.features.agents.agent_sessions import AgentSessionWorker
from branespace.app.server.features.agents.agent_sessions.worker import _safe_agent_run_failure
from branespace.app.services.agents.composition_presets import (
    create_agent_run_composition_preset,
)
from branespace.app.services.agents.composition_presets.reasoning import save_preference
from branespace.app.services.agents.runs.core import inspect_agent_run_model_authority
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    MAX_SESSION_REASON_BYTES,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
    new_worker_generation_id,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.contracts import (
    AgentRunCommandProjection,
)
from tests.integration.agents.runs.invocation.test_conversation_history_egress_authority import (
    HISTORY_PROFILE,
    _activate_history_fixture,
    _grant_history_pair,
    _write_history_fixture_plugins,
)
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE, CORE_PLUGIN_SOURCE_ROOT
from tests.support.plugins.lifecycle import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    MODEL_ID,
    MODEL_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    grant_model_authority,
    initialized_home,
)


class BasicConversationHistoryAdmissionTests(unittest.TestCase):
    def test_missing_history_grant_fails_before_run_and_exact_grant_allows_fresh_turn(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            call_log = root / "model-calls.log"
            _write_history_fixture_plugins(source_root, call_log=call_log)
            app_home = initialized_home(root)
            _activate_history_fixture(app_home, source_root)
            grant_model_authority(app_home, source_root)
            source_roots = (source_root,)
            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=source_roots,
            )
            self.addCleanup(runtime.close)
            authority = inspect_agent_run_model_authority(
                storage_provider=runtime._publication_metadata.storage_provider,
                home=app_home,
                runtime_snapshot=runtime,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                agent_provider_id=AGENT_PROVIDER_ID,
                expected_agent_provider_plugin_id=AGENT_PLUGIN_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                expected_model_provider_plugin_id=MODEL_PLUGIN_ID,
                model_id=MODEL_ID,
                execution_profile=HISTORY_PROFILE,
            )
            self.assertEqual(
                tuple((grant.kind, grant.state) for grant in authority.required_grants),
                (("leaf_model", "active"), ("conversation_history", "missing")),
            )
            preset = create_agent_run_composition_preset(
                home=app_home,
                display_name="Basic history permission fixture",
                agent_provider_id=AGENT_PROVIDER_ID,
                agent_provider_plugin_id=AGENT_PLUGIN_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_provider_plugin_id=MODEL_PLUGIN_ID,
                model_id=MODEL_ID,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id="local.node.operator",
            ).preset
            save_preference(
                app_home,
                "model-only",
                preset.preset_id,
                preset.revision,
                None,
                "high",
                actor="local.node.operator",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
            service = AgentSessionService(
                app_home=app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            session = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="basic-history-admission-session",
            ).session
            worker = AgentSessionWorker(
                service=service,
                command=AppAgentRunCommand(
                    storage_provider=runtime._publication_metadata.storage_provider,
                    app_home=app_home,
                    plugin_source_roots=source_roots,
                    runtime_loading_result=runtime,
                ),
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            def submit(key: str) -> AgentSessionTurnRecord:
                return service.submit_turn(
                    session_id=session.session_id,
                    preset_id=preset.preset_id,
                    preset_revision=preset.revision,
                    model_id=None,
                    text_blocks=("hi",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=key,
                ).turn

            async def wait_for_terminal(turn_id: str) -> AgentSessionTurnRecord:
                for _ in range(300):
                    current = service.get_turn(session_id=session.session_id, turn_id=turn_id)
                    if current.state in {
                        AgentSessionTurnState.COMPLETED,
                        AgentSessionTurnState.FAILED,
                        AgentSessionTurnState.OUTCOME_UNKNOWN,
                    }:
                        return current
                    await asyncio.sleep(0.01)
                self.fail(f"turn did not terminate: {current.state}; {current.reason_code}")

            async def exercise() -> None:
                first = submit("basic-history-admission-denied")
                self.assertEqual(first.execution_profile, HISTORY_PROFILE)
                await worker.start()
                try:
                    denied = await wait_for_terminal(first.turn_id)
                    self.assertEqual(denied.state, AgentSessionTurnState.FAILED, denied)
                    self.assertEqual(denied.reason_code, "agent_run_authority_denied")
                    self.assertIn("Text", denied.reason)
                    self.assertIn("messages without files", denied.reason)
                    self.assertNotIn("number of model requests", denied.reason)
                    self.assertEqual((denied.job_id, denied.run_id, denied.move_id), (None,) * 3)
                    self.assertFalse(call_log.exists())
                    with closing(connect_database(database_path(app_home))) as connection:
                        denied_events = SQLiteEventStore(connection).list_events()
                    forbidden = {
                        JOB_CREATED_EVENT_TYPE,
                        RUN_CREATED_EVENT_TYPE,
                        MOVE_CREATED_EVENT_TYPE,
                        AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                        MODEL_INVOCATION_STARTED_EVENT_TYPE,
                        AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
                    }
                    self.assertFalse(forbidden.intersection(e.event_type for e in denied_events))
                    failure_events = [
                        event
                        for event in denied_events
                        if event.event_type == AGENT_SESSION_TURN_FAILED_EVENT_TYPE
                    ]
                    self.assertEqual(len(failure_events), 1)
                    self.assertEqual(failure_events[0].payload["turn_id"], denied.turn_id)
                    self.assertEqual(
                        failure_events[0].payload["reason_code"], "agent_run_authority_denied"
                    )

                    granted = await asyncio.to_thread(_grant_history_pair, app_home, runtime)
                    self.assertTrue(granted.conjunction_active)
                    second = await asyncio.to_thread(submit, "basic-history-admission-granted")
                    worker.wake()
                    completed = await wait_for_terminal(second.turn_id)
                    self.assertEqual(completed.state, AgentSessionTurnState.COMPLETED, completed)
                    self.assertIsNotNone(completed.run_id)
                    self.assertIsNotNone(completed.move_id)
                    self.assertIsNotNone(completed.output_message_id)
                    self.assertEqual(call_log.read_text(encoding="utf-8"), "called high\n")
                    with closing(connect_database(database_path(app_home))) as connection:
                        selections = SQLiteEventStore(connection).list_events_by_type(
                            event_types=(AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,)
                        )
                    self.assertEqual(
                        tuple(event.payload["turn_id"] for event in selections),
                        (completed.turn_id,),
                    )
                    retained = service.get_turn(
                        session_id=session.session_id, turn_id=denied.turn_id
                    )
                    self.assertEqual(retained.state, AgentSessionTurnState.FAILED)
                    self.assertEqual(retained.reason_code, "agent_run_authority_denied")
                finally:
                    await worker.stop()

            asyncio.run(exercise())

    @staticmethod
    def denied_projection() -> AgentRunCommandProjection:
        return AgentRunCommandProjection(
            command_name="kernel.agent_runs.invoke",
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            initiator_kind="local_operator",
            initiator_id="local.node.operator",
            capability_name="agent.run",
            requested_agent_provider_id=AGENT_PROVIDER_ID,
            requested_model_provider_id=MODEL_PROVIDER_ID,
            selected_model_id=MODEL_ID,
            result_state="failed",
            result_reason="exact agent run authority is required.",
            idempotency_state=None,
            idempotency_reason=None,
            idempotency_record_state=None,
            idempotency_failure_category=None,
            idempotency_failure_reason=None,
            invocation_state="admission_denied",
            invocation_reason="exact agent run authority is required.",
            agent_run_invocation_id=None,
            job_id=None,
            run_id=None,
            move_id=None,
            child_model_invocation_id=None,
            response_payload=None,
            trace_event_id=None,
            trace_event_sequence=None,
        )

    def test_no_run_guidance_requires_exact_denial_without_effect_evidence(self) -> None:
        denied = self.denied_projection()
        code, reason = _safe_agent_run_failure(denied)
        self.assertEqual(code, "agent_run_authority_denied")
        self.assertIn("No Agent Run started", reason)
        self.assertLessEqual(len(reason.encode("utf-8")), MAX_SESSION_REASON_BYTES)
        changes = (
            {"result_state": "outcome_unknown"},
            {"result_state": "completed"},
            {"invocation_state": "failed"},
            {"invocation_reason": "untrusted provider denial text"},
            *(
                {field: "00000000-0000-4000-8000-000000000001"}
                for field in (
                    "job_id",
                    "run_id",
                    "move_id",
                    "child_model_invocation_id",
                    "model_invocation_terminal_event_id",
                )
            ),
        )
        for change in changes:
            with self.subTest(change=change):
                code, reason = _safe_agent_run_failure(replace(denied, **change))
                self.assertNotEqual(code, "agent_run_authority_denied")
                self.assertNotIn("No Agent Run started", reason)
                self.assertNotIn("untrusted provider denial text", reason)

    def test_worker_names_known_setup_failures_only_with_matching_evidence(self) -> None:
        for state, cause, expected in (
            ("not_routed", "agent run binding is unavailable.", "agent_run_binding_unavailable"),
            (
                "handler_missing",
                "agent run handler is unavailable.",
                "agent_run_handler_unavailable",
            ),
            (
                "unavailable",
                "Exact model authorization service is unavailable.",
                "agent_run_authority_unavailable",
            ),
            (
                "unavailable",
                "agent run lifecycle initialization failed.",
                "agent_run_initialization_unavailable",
            ),
        ):
            with self.subTest(cause=cause):
                failed = replace(
                    self.denied_projection(),
                    invocation_state=state,
                    invocation_reason=cause,
                    result_reason=cause,
                )
                for result_state in (state, "failed"):
                    code, reason = _safe_agent_run_failure(
                        replace(failed, result_state=result_state)
                    )
                    self.assertEqual(code, expected)
                    self.assertLessEqual(len(reason.encode()), MAX_SESSION_REASON_BYTES)
                for changes in (
                    {"result_state": "outcome_unknown"},
                    {"invocation_reason": "private detail"},
                ):
                    code, reason = _safe_agent_run_failure(replace(failed, **changes))
                    self.assertEqual(code, "agent_run_failed")
                    self.assertNotIn("private detail", reason)

    def test_storage_refusal_requires_an_unstarted_command(self) -> None:
        unavailable = replace(
            self.denied_projection(),
            result_state="unavailable",
            result_reason="agent run idempotency is unavailable.",
            invocation_state=None,
            invocation_reason=None,
        )
        code, reason = _safe_agent_run_failure(unavailable)
        self.assertEqual(code, "agent_run_request_storage_unavailable")
        self.assertIn("database", reason)
        self.assertLessEqual(len(reason.encode()), MAX_SESSION_REASON_BYTES)
        for changes in (
            {"job_id": "00000000-0000-4000-8000-000000000001"},
            {"result_state": "outcome_unknown"},
            {"result_reason": "private detail"},
            {"idempotency_state": "reserved"},
        ):
            with self.subTest(changes=changes):
                code, reason = _safe_agent_run_failure(replace(unavailable, **changes))
                self.assertEqual(code, "agent_run_failed")
                self.assertNotIn("private detail", reason)


if __name__ == "__main__":
    unittest.main()
