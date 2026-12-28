"""Deliver an operator update through the actual hosted worker/model/tool loop."""

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.data_layer.sqlite.agents.pending_inputs.steering import (
    SQLiteSteeringInputContentStore,
)
from branespace.data_layer.sqlite.substrate.content.store import SQLiteStructuredContentStore
from tests.integration.agents.function_tool_preparation.submissions import test_submission as hosted


class SteeringTests(unittest.TestCase):
    def hosted_fixture(self):
        fixture = hosted.FunctionToolHostedWebEndpointTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        return fixture

    def exercise_model_rounds(self, fixture, *, before=None, after=None):
        invoke = FunctionToolModelMoves.invoke
        runs = []

        def observed(moves, **values):
            run_id = moves._bound.identity.run_id
            runs.append(run_id)
            ordinal = len(runs)
            if before is not None:
                before(ordinal, run_id)
            result = invoke(moves, **values)
            if after is not None:
                after(ordinal, run_id)
            return result

        with patch.object(FunctionToolModelMoves, "invoke", observed):
            fixture.exercise_hosted_tool_worker(retire=False)
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[0], runs[1])

    def enqueue_at_boundary(self, service, run_id, text, *, edit=False):
        with service.transaction(readonly=True) as store:
            turn = store.turn_for_run(run_id)
        arguments = dict(
            session_id=turn.conversation_id,
            input_id=str(uuid4()),
            mode="steer",
            target_turn_id=turn.turn_id,
            command=dict(
                family="steer",
                submission=dict(text="Draft update " + uuid4().hex if edit else text),
            ),
        )
        if not edit:
            return service.enqueue(**arguments)

        with service.transaction(readonly=True) as store:
            before = store._events.list_events()
        with (
            patch.object(
                SQLiteSteeringInputContentStore,
                "_insert",
                side_effect=RuntimeError("Insert failed"),
            ),
            self.assertRaisesRegex(RuntimeError, "Insert failed"),
        ):
            service.enqueue(**arguments)
        with service.transaction(readonly=True) as store:
            self.assertIsNone(store.get(arguments["input_id"]))
            self.assertEqual(store._events.list_events(), before)
        item = service.enqueue(**arguments)
        with patch.object(
            SQLiteStructuredContentStore,
            "read",
            side_effect=AssertionError("Steering edit JSON read"),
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
        self.addCleanup(service.close)
        late = []

        def after(ordinal, run_id):
            if ordinal == 2:
                late.append(self.enqueue_at_boundary(service, run_id, "A late update"))

        self.exercise_model_rounds(fixture, after=after)
        self.assertNotIn("A late update", repr(fixture.h.requests()))
        snapshot = service.snapshot(late[0].session_id)
        self.assertEqual(snapshot["items"][0]["state"], "held")
        self.assertEqual(snapshot["items"][0]["reason"], "update_not_delivered")
        self.assertIsNone(service.claim(late[0].session_id))

    def test_update_is_user_context_with_canonical_lineage_and_no_tool_fabrication(self):
        fixture = self.hosted_fixture()
        service = PendingInputs(fixture.h.home)
        self.addCleanup(service.close)
        original = PendingInputs.model_updates_in_current_transaction
        updates = []
        selected = []

        def before(ordinal, run_id):
            text = "Use metric units." if ordinal == 1 else "Please summarize in two sentences."
            updates.append(self.enqueue_at_boundary(service, run_id, text, edit=True))

        def boundary(owner, *, store, content, run_id, invocation_id):
            with patch.object(content, "read", side_effect=AssertionError("Steering JSON read")):
                result = original(
                    owner, store=store, content=content, run_id=run_id, invocation_id=invocation_id
                )
            selected.append(invocation_id)
            return result

        with patch.object(PendingInputs, "model_updates_in_current_transaction", boundary):
            self.exercise_model_rounds(fixture, before=before)
        self.assertEqual(len(set(selected)), 2)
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
