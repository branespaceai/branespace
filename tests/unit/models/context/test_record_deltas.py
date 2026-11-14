"""Canonical changes preserve order, reject bad ancestry and bound reconstruction."""

import copy
import unittest
from types import SimpleNamespace

from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.record_deltas import make_record, reconstruct_record


class ContextRecordDeltaTests(unittest.TestCase):
    def test_selection_reader_keeps_full_records_and_rejects_changed_digest(self):
        from uuid import uuid4

        from branespace.app.services.agents.sessions.context.selection import read_context_selection
        from branespace.kernel.domain.agents.sessions.context_selection import (
            context_selection_event_payload,
        )
        from branespace.kernel.domain.agents.sessions.history_contracts import (
            CONVERSATION_HISTORY_SELECTION_DIGEST,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
            AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
            AGENT_SESSION_TURN_EVENT_SOURCE,
            AgentSessionTurnValidationError,
        )

        value = dict(
            context_selection_event_payload(
                dict(
                    turn_id=str(uuid4()),
                    conversation_id=str(uuid4()),
                    candidate_watermark=10,
                    execution_profile=AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
                    agent_provider_id="example.agent",
                    agent_provider_plugin_id="example.agent",
                    selection_contract_digest=CONVERSATION_HISTORY_SELECTION_DIGEST,
                    truncated=False,
                    selected_turns=[],
                )
            )
        )
        original = SimpleNamespace(
            id="original",
            sequence=20,
            actor_id="actor",
            payload=value,
            source=AGENT_SESSION_TURN_EVENT_SOURCE,
            event_type=AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
        )
        self.assertEqual(read_context_selection(None, original), value)
        delta = copy.deepcopy(original)
        delta.payload = {key: item for key, item in value.items() if key != "selected_turns"}
        delta.payload.update(
            parent_operation_id=value["conversation_id"],
            record=make_record([], key="turn_id", position_base=1),
        )
        events = SimpleNamespace(read_context_record_window=lambda **_: (delta,))
        self.assertEqual(read_context_selection(events, delta), value)
        delta.payload["record"]["digest"] = "sha256:" + "0" * 64
        with self.assertRaises(AgentSessionTurnValidationError):
            read_context_selection(events, delta)
        original.event_type = "foreign.operation"
        with self.assertRaises(AgentSessionTurnValidationError):
            read_context_selection(None, original)

    def test_generation_operation_duplicates_and_foreign_ids_are_rejected(self):
        from branespace.kernel.domain.model_context.persistence import (
            CONTEXT_EVENT_SOURCE,
            CONTEXT_GENERATION_PUBLISHED,
            CONTEXT_OPERATION_STARTED,
        )
        from branespace.kernel.domain.model_context.record_deltas import (
            generation_namespace,
            require_generation_record,
        )

        start = SimpleNamespace(
            sequence=1,
            actor_id="actor",
            source=CONTEXT_EVENT_SOURCE,
            event_type=CONTEXT_OPERATION_STARTED,
            payload={
                "operation_id": "op",
                "conversation_id": "c",
                "model_target": {"model": "local"},
                "compaction_provider_id": "compact",
                "compaction_revision": "one",
                "profile_revision": "one",
            },
        )
        published = SimpleNamespace(
            sequence=2,
            actor_id="actor",
            source=CONTEXT_EVENT_SOURCE,
            event_type=CONTEXT_GENERATION_PUBLISHED,
            payload={
                "operation_id": "op",
                "conversation_id": "c",
                "parent_operation_id": generation_namespace(start.payload),
            },
        )
        require_generation_record(published, (start, published))
        wrong_start = copy.deepcopy(start)
        wrong_start.payload["operation_id"] = "foreign"
        wrong_domain = copy.deepcopy(start)
        wrong_domain.payload["model_target"] = {"model": "other"}
        for evidence in (
            (published,),
            (start, published, published),
            (start, start, published),
            (wrong_start, published),
            (wrong_domain, published),
        ):
            with self.subTest(evidence=evidence), self.assertRaises(ContextBudgetError):
                require_generation_record(published, evidence)

    def event(self, number, rows, previous=None, window=(), **values):
        old = [] if previous is None else self.read(previous, window)
        record = make_record(rows, key="id", parent=previous, previous=old, **values)
        return SimpleNamespace(
            id=str(number),
            sequence=number,
            actor_id="actor",
            source="source",
            event_type="generation",
            payload={"parent_operation_id": "conversation", "record": record},
        )

    def read(self, event, window):
        return reconstruct_record(
            event,
            window,
            key="id",
            namespace="conversation",
            event_type="generation",
            source="source",
        )

    def rows(self, *ids):
        return [{"position": i, "id": value, "revision": "1"} for i, value in enumerate(ids)]

    def test_only_changed_items_are_written_and_order_is_reconstructed(self):
        first = self.event(1, self.rows("a", "b", "c"))
        second = self.event(2, self.rows("b", "c", "d"), first, (first,))
        self.assertEqual(second.payload["record"]["removed"], ["a"])
        self.assertEqual(second.payload["record"]["added"], [self.rows("b", "c", "d")[-1]])
        self.assertEqual(self.read(second, (second, first)), self.rows("b", "c", "d"))
        third = self.event(3, self.rows("d", "b", "c"), second, (second, first))
        self.assertEqual(self.read(third, (third, second, first)), self.rows("d", "b", "c"))

    def test_checkpoints_bound_ancestry_and_keep_the_predecessor(self):
        window = ()
        for i in range(1, 101):
            event = self.event(i, self.rows("a", str(i)), window[0] if window else None, window)
            window = (event, *window)[:33]
            self.assertEqual(self.read(event, window), self.rows("a", str(i)))
            self.assertEqual(event.payload["record"]["checkpoint"], (i - 1) % 32 == 0)
            self.assertEqual(len(event.payload["record"]["added"]), 2 if (i - 1) % 32 == 0 else 1)

    def test_tamper_missing_parent_fork_cycle_and_digest_are_rejected(self):
        first = self.event(1, self.rows("a"))
        second = self.event(2, self.rows("a", "b"), first, (first,))
        changes = (
            {"parent_event_id": "missing"},
            {"parent_event_id": "2"},
            {"depth": 2},
            {"removed": ["missing"]},
            {"count": 9},
            {"digest": "sha256:wrong"},
            {"added": self.rows("a")},
            {"checkpoint": True},
            {"schema": "unknown"},
        )
        for change in changes:
            altered = copy.deepcopy(second)
            altered.payload["record"].update(change)
            with self.subTest(change=change), self.assertRaises(ContextBudgetError):
                self.read(altered, (altered, first))
        with self.assertRaises(ContextBudgetError):
            self.read(second, (second,))
        with self.assertRaises(ContextBudgetError):
            self.read(second, (second, first, first))
        foreign = copy.deepcopy(first)
        foreign.payload["parent_operation_id"] = "another"
        with self.assertRaises(ContextBudgetError):
            self.read(second, (second, foreign))

    def test_explicit_compaction_change_checkpoints(self):
        first = self.event(1, self.rows("a"))
        changed = self.event(2, self.rows("b"), first, (first,), force_checkpoint=True)
        self.assertTrue(changed.payload["record"]["checkpoint"])
        self.assertEqual(changed.payload["record"]["parent_event_id"], first.id)
        self.assertEqual(self.read(changed, (changed, first)), self.rows("b"))

    def test_selection_positions_remain_one_based(self):
        rows = [{"position": 1, "id": "a"}]
        record = make_record(rows, key="id", position_base=1)
        event = SimpleNamespace(
            id="1",
            sequence=1,
            actor_id="actor",
            source="source",
            event_type="selection",
            payload={"parent_operation_id": "conversation", "record": record},
        )
        self.assertEqual(
            reconstruct_record(
                event,
                (event,),
                key="id",
                namespace="conversation",
                event_type="selection",
                source="source",
                position_base=1,
            ),
            rows,
        )
