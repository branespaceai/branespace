from __future__ import annotations

import asyncio
import base64
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.server.features.agents.agent_sessions import (
    AgentSessionWorker,
    AppAgentSessionEndpoint,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.agents.sessions import (
    AgentSessionService,
)
from branespace.app.services.artifacts import import_artifact
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContextualRequest,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AgentSessionTurnAttachment,
    AgentSessionTurnState,
    new_worker_generation_id,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    CORE_PLUGIN_SOURCE_ROOT,
    _BlockingSuccessfulAgentRunCommand,
    _FailedAgentRunCommand,
    _SuccessfulAgentRunCommand,
    _ThrowingActivityHub,
    configured_service,
    create_and_submit,
)


class DurableAgentSessionWorkerTests(unittest.TestCase):
    def test_worker_dispatches_contextual_profile_with_exact_transient_artifact_bytes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            content = b"worker contextual attachment"
            imported = import_artifact(
                home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                content=content,
                display_name="worker.png",
                media_type="image/png",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-worker-create",
            )
            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Inspect the exact image.",),
                attachments=(
                    AgentSessionTurnAttachment(
                        position=1,
                        artifact_id=imported.artifact_id,
                        artifact_version_id=imported.version_id,
                        content_object_id=imported.content_object_id,
                        display_name=imported.display_name,
                        media_type=imported.media_type,
                        size_bytes=imported.content_size_bytes,
                    ),
                ),
                attachment_egress_confirmed=True,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-worker-submit",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.turn.session_id,
                            turn_id=submitted.turn.turn_id,
                        )
                        if current.state == AgentSessionTurnState.COMPLETED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("contextual durable session worker did not complete")
                finally:
                    await worker.stop()

            asyncio.run(exercise())

        self.assertEqual(command.invocation_count, 1)
        call = command.calls[0]
        self.assertEqual(
            call["execution_profile"],
            AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        )
        request_payload = call["request_payload"]
        assert isinstance(request_payload, dict)
        validated = AgentRunContextualRequest.from_payload(request_payload)
        self.assertEqual(
            validated.payload["goal"],
            ({"type": "text", "text": "Inspect the exact image."},),
        )
        self.assertEqual(len(validated.payload["attachments"]), 1)
        artifact_block = validated.payload["attachments"][0]
        self.assertEqual(artifact_block["artifact_version_id"], imported.version_id)
        self.assertEqual(base64.b64decode(artifact_block["data"]), content)

    def test_http_thread_wakes_the_process_owned_worker_without_waiting_for_its_poll_interval(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="thread-wake-create",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=30.0,
            )
            endpoint = AppAgentSessionEndpoint(service=service, worker=worker)

            async def exercise() -> str:
                await worker.start()
                try:
                    await asyncio.sleep(0.05)
                    submitted = await asyncio.to_thread(
                        endpoint.submit_turn,
                        session_id=created.session.session_id,
                        preset_id=preset_id,
                        preset_revision=preset_revision,
                        model_id=None,
                        text_blocks=("Wake Core from the HTTP worker thread.",),
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key="thread-wake-submit",
                    )
                    for _ in range(100):
                        current = service.get_turn(
                            session_id=created.session.session_id,
                            turn_id=submitted.turn.turn_id,
                        )
                        if current.state == AgentSessionTurnState.COMPLETED.value:
                            return submitted.turn.turn_id
                        await asyncio.sleep(0.01)
                    self.fail("cross-thread wake did not dispatch before the 30s poll")
                finally:
                    await worker.stop()

            turn_id = asyncio.run(exercise())
            completed = service.get_turn(
                session_id=created.session.session_id,
                turn_id=turn_id,
            )

        self.assertEqual(command.invocation_count, 1)
        self.assertEqual(completed.state, AgentSessionTurnState.COMPLETED.value)

    def test_running_cancellation_fences_output_and_settles_after_provider_returns(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="running-cancel",
            )
            command = _BlockingSuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    started = await asyncio.to_thread(command.started.wait, 1.0)
                    self.assertTrue(started, "provider call did not start")
                    requested = await asyncio.to_thread(
                        service.cancel_turn,
                        session_id=submitted.session_id,
                        turn_id=submitted.turn_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key="running-cancel-command",
                    )
                    self.assertEqual(
                        requested.turn.state,
                        AgentSessionTurnState.CANCELLATION_REQUESTED.value,
                    )
                    command.release.set()
                    for _ in range(100):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.CANCELLED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("running cancellation did not settle")
                finally:
                    command.release.set()
                    await worker.stop()

            asyncio.run(exercise())
            current = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(current.state, AgentSessionTurnState.CANCELLED.value)
        self.assertEqual(current.output_text_blocks, ())
        self.assertIsNone(current.output_message_id)
        self.assertEqual(current.job_id, command.job_id)

    def test_worker_completes_in_background_and_reload_reads_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="worker",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.COMPLETED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("durable session worker did not complete the queued turn.")
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            ).get_session(session_id=submitted.session_id)

        self.assertEqual(command.invocation_count, 1)
        self.assertEqual(reopened.turns[0].state, AgentSessionTurnState.COMPLETED.value)
        self.assertEqual(reopened.turns[0].output_text_blocks, ("durable model output",))
        self.assertEqual(reopened.turns[0].job_id, command.job_id)

    def test_activity_sink_failure_does_not_strand_turns_or_stop_the_worker(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            first = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="activity-failure-first",
            )
            second = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="activity-failure-second",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            activity_hub = _ThrowingActivityHub()
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                activity_hub=activity_hub,
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(300):
                        states = tuple(
                            service.get_turn(
                                session_id=turn.session_id,
                                turn_id=turn.turn_id,
                            ).state
                            for turn in (first, second)
                        )
                        if states == (
                            AgentSessionTurnState.COMPLETED.value,
                            AgentSessionTurnState.COMPLETED.value,
                        ):
                            return
                        await asyncio.sleep(0.01)
                    self.fail("activity sink failure stranded a durable conversation turn")
                finally:
                    await worker.stop()

            asyncio.run(exercise())

        self.assertEqual(command.invocation_count, 2)
        self.assertGreaterEqual(activity_hub.sink_calls, 4)
        self.assertGreaterEqual(activity_hub.delivery_attempts, 4)

    def test_worker_persists_safe_specific_agent_run_failure_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="worker-known-failure",
            )
            command = _FailedAgentRunCommand(
                app_home=service.app_home,
                reason="bound_model_failed",
            )
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.FAILED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("durable session worker did not persist the known failure")
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            ).get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                lineage = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="brane",
                    target_id=reopened.submitted_message_id,
                    relation_types=(CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                    limit=2,
                )

        self.assertEqual(reopened.reason_code, "bound_model_failed")
        self.assertEqual(
            reopened.reason,
            "The selected model provider failed while processing this request.",
        )
        self.assertEqual(reopened.agent_run_invocation_id, command.invocation_id)
        self.assertEqual(reopened.job_id, command.job_id)
        self.assertEqual(reopened.run_id, command.run_id)
        self.assertEqual(reopened.move_id, command.move_id)
        self.assertEqual(len(lineage), 1)
        self.assertEqual(
            tuple(
                participant.target_id
                for participant in lineage[0].participants
                if participant.role == "model_invocation_event"
            ),
            (command.latest_result.model_terminal_event_id,),
        )

    def test_worker_does_not_persist_untrusted_provider_failure_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="worker-untrusted-failure",
            )
            command = _FailedAgentRunCommand(
                app_home=service.app_home,
                reason="provider body contained sensitive upstream content",
            )
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.FAILED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("durable session worker did not persist the fallback failure")
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(reopened.reason_code, "agent_run_failed")
        self.assertEqual(reopened.reason, "The Agent Run did not complete successfully.")
        self.assertNotIn("sensitive upstream content", reopened.reason)

    def test_worker_shutdown_waits_for_an_in_flight_provider_call_to_settle(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="shutdown",
            )
            command = _BlockingSuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                started = await asyncio.to_thread(command.started.wait, 1.0)
                self.assertTrue(started, "provider call did not start")
                stopping = asyncio.create_task(worker.stop())
                await asyncio.sleep(0.02)
                self.assertFalse(stopping.done(), "shutdown abandoned active provider custody")
                command.release.set()
                await asyncio.wait_for(stopping, timeout=1.0)

            asyncio.run(exercise())
            reopened = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            ).get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(reopened.state, AgentSessionTurnState.COMPLETED.value)
        self.assertEqual(reopened.output_text_blocks, ("durable model output",))


if __name__ == "__main__":
    unittest.main()
