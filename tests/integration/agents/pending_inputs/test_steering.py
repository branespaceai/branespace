"""Deliver an operator update through the actual hosted worker/model/tool loop."""

import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from tests.integration.agents.function_tool_preparation.submissions import test_submission as hosted


class SteeringTests(unittest.TestCase):
    def hosted_fixture(self):
        from tests.integration.agents.function_tool_preparation.storage import (
            fixture as storage_fixture,
        )
        from tests.integration.agents.function_tools.profiles import test_tool_options as options
        from tests.integration.agents.function_tools.storage import test_launch
        from tests.integration.models.context.agent_fixture import (
            with_context_install,
            with_context_profile,
        )

        case = storage_fixture.test_preparation.FunctionToolProfilePreparationTests
        worker = test_launch.worker_fixture.WORKER_SOURCE.replace(
            "layout=base,", "layout=(*context.conversation_history_handles, *base),"
        )
        fixture = hosted.FunctionToolHostedWebEndpointTests()
        self.addCleanup(fixture.doCleanups)
        with (
            patch.object(options, "_install", with_context_install(options._install)),
            patch.object(case, "harness", with_context_profile(case.harness)),
            patch.object(test_launch.worker_fixture, "WORKER_SOURCE", worker),
        ):
            fixture.setUp()
        return fixture

    def enqueue_at_boundary(self, service, store, run_id, text, *, content=None):
        turn = store.turn_for_run(run_id)
        # Exercise the ordinary enqueue owner in the worker's real writer;
        # opening a second writer here would deadlock this deterministic hook.
        context = SimpleNamespace(session=SimpleNamespace(structured_content=content))
        with patch.object(
            service, "content_transaction", return_value=nullcontext((context, store))
        ):
            arguments = dict(
                session_id=turn.conversation_id,
                input_id=str(uuid4()),
                mode="steer",
                target_turn_id=turn.turn_id,
                command=dict(
                    family="steer",
                    submission=dict(text="Draft update " + uuid4().hex if content else text),
                ),
            )
            if content is None:
                return service.enqueue(**arguments)
            before = store._events.list_events()
            with (
                patch.object(store._steering, "_insert", side_effect=RuntimeError("Insert failed")),
                self.assertRaisesRegex(RuntimeError, "Insert failed"),
            ):
                service.enqueue(**arguments)
            self.assertIsNone(store.get(arguments["input_id"]))
            self.assertEqual(store._events.list_events(), before)
            item = service.enqueue(**arguments)
            with patch.object(
                content, "read", side_effect=AssertionError("Steering edit JSON read")
            ):
                return service.edit(
                    session_id=item.session_id,
                    input_id=item.input_id,
                    revision=item.revision,
                    action="edit",
                    text=text,
                )

    def test_update_after_last_model_boundary_is_held_for_review(self):
        fixture = self.hosted_fixture()
        service = PendingInputs(fixture.h.home)
        original = PendingInputs.model_updates_in_current_transaction
        late = []
        calls = 0

        def boundary(owner, *, store, content, run_id, invocation_id):
            nonlocal calls
            calls += 1
            selected = original(
                owner, store=store, content=content, run_id=run_id, invocation_id=invocation_id
            )
            if calls == 2:
                late.append(self.enqueue_at_boundary(service, store, run_id, "A late update"))
            return selected

        with patch.object(PendingInputs, "model_updates_in_current_transaction", boundary):
            fixture.exercise_hosted_tool_worker(retire=False)
        self.assertEqual(calls, 2)
        self.assertNotIn("A late update", repr(fixture.h.requests()))
        snapshot = service.snapshot(late[0].session_id)
        self.assertEqual(snapshot["items"][0]["state"], "held")
        self.assertEqual(snapshot["items"][0]["reason"], "update_not_delivered")
        self.assertIsNone(service.claim(late[0].session_id))

    def test_update_is_user_context_with_canonical_lineage_and_no_tool_fabrication(self):
        fixture = self.hosted_fixture()
        service = PendingInputs(fixture.h.home)
        original = PendingInputs.model_updates_in_current_transaction
        updates = []
        calls = 0

        def boundary(owner, *, store, content, run_id, invocation_id):
            nonlocal calls
            calls += 1
            if calls in (1, 2):
                item = self.enqueue_at_boundary(
                    service,
                    store,
                    run_id,
                    "Use metric units." if calls == 1 else "Please summarize in two sentences.",
                    content=content,
                )
                updates.append(item)
            with patch.object(content, "read", side_effect=AssertionError("Steering JSON read")):
                return original(
                    owner, store=store, content=content, run_id=run_id, invocation_id=invocation_id
                )

        with patch.object(PendingInputs, "model_updates_in_current_transaction", boundary):
            fixture.exercise_hosted_tool_worker(retire=False)
        self.assertEqual(calls, 2)
        first, second = fixture.h.requests()
        self.assertNotIn("Please summarize", str(first))
        self.assertIn("Please summarize in two sentences.", str(second["input"]))
        self.assertNotIn("Please summarize", str(second["tool_exchange"]))
        self.assertNotIn("Please summarize", str(second.get("instructions")))
        events = fixture.h.events.list_events()
        self.assertNotIn("Please summarize", repr(events))
        selected = [
            e for e in events if e.event_type == "kernel.conversation_inputs.model_context.selected"
        ]
        self.assertEqual(len(selected), 2)
        self.assertEqual(list(selected[0].payload["input_ids"]), [updates[0].input_id])
        self.assertEqual(
            list(selected[1].payload["input_ids"]), [item.input_id for item in updates]
        )
        self.assertIn("Use metric units.", str(first["input"]))
        self.assertIn("Use metric units.", str(second["input"]))
        self.assertEqual(service.snapshot(updates[0].session_id)["items"], [])

    def test_background_queue_starts_real_hosted_turn_without_browser_submission(self):
        import time

        from branespace.app.server.features.agents.agent_sessions.composition import (
            AppAgentSessionEndpoint,
        )
        from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
            AppPendingInputEndpoint,
        )

        fixture = self.hosted_fixture()
        owner = AppPendingInputEndpoint(
            home=fixture.h.home,
            session=AppAgentSessionEndpoint(service=fixture.f.f.sessions, worker=None),
            function_tools=fixture.endpoint,
            routing=None,
        )
        self.addCleanup(owner.close)
        owner.start()
        input_id = str(uuid4())

        def queued_submit(**changes):
            if changes:
                return fixture.endpoint.submit(
                    **fixture.surface,
                    session_id=fixture.f.f.session_id,
                    preset_id=fixture.f.roles.profile.record.preset_id,
                    expected_revision=fixture.f.roles.profile.record.revision,
                    computer_allowance=1,
                    delegation_lifetime_seconds=600,
                    read_requests=[],
                    idempotency_key="pending-input-" + input_id,
                    **changes,
                )
            owner.enqueue(
                session_id=fixture.f.f.session_id,
                input_id=input_id,
                mode="queue",
                family="function_tools",
                target_turn_id=None,
                surface=fixture.surface,
                submission=dict(
                    preset_id=fixture.f.roles.profile.record.preset_id,
                    expected_revision=fixture.f.roles.profile.record.revision,
                    goal=[dict(type="text", text="Use the selected tool, then answer.")],
                    computer_allowance=1,
                    delegation_lifetime_seconds=600,
                    read_requests=[],
                ),
            )
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                snapshot = owner.snapshot(session_id=fixture.f.f.session_id)
                if snapshot["items"] and snapshot["items"][0]["state"] == "running":
                    return fixture.endpoint.read_submission(
                        **fixture.surface,
                        session_id=fixture.f.f.session_id,
                        idempotency_key="pending-input-" + input_id,
                    )
                if snapshot["items"] and snapshot["items"][0]["state"] == "held":
                    self.fail(str(snapshot["items"][0]["reason"]))
                time.sleep(0.01)
            self.fail("Core did not admit the queued turn")

        from branespace.data_layer.sqlite.agents.pending_inputs.commands import (
            PersonalCommandContentStore,
        )

        command_reads = 0
        original_read = PersonalCommandContentStore.read

        def relational_read(store, **kwargs):
            nonlocal command_reads
            with patch.object(
                store._content, "read", side_effect=AssertionError("Serialized command read")
            ):
                result = original_read(store, **kwargs)
            self.assertEqual(result["family"], "function_tools")
            command_reads += 1
            return result

        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from branespace.app.services.agents.sessions.runtime import function_tool_web

        def admitted_service(**kwargs):
            # This persistence rehearsal explicitly supplies complete test-host admission.
            # Production selected-profile admission is a separate unfinished boundary.
            return function_tool_service(
                **kwargs,
                execution_storage=PersonalExecutionStorage(
                    kwargs["storage_provider"], _legacy_allowed=True
                ),
            )

        function_tool_service = function_tool_web.AgentSessionService
        fixture.submit = queued_submit
        with (
            patch.object(function_tool_web, "AgentSessionService", admitted_service),
            patch.object(PersonalCommandContentStore, "read", relational_read),
        ):
            fixture.exercise_hosted_tool_worker(retire=False)
        self.assertGreater(command_reads, 0)
        self.assertEqual(owner.snapshot(session_id=fixture.f.f.session_id)["items"], [])
