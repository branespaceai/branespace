from __future__ import annotations

import unittest
from pathlib import Path

from branespace.app.services.governance.capabilities.invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.models.inference import (
    invoke_model_inference_with_trace,
)
from branespace.app.services.models.inference.invocation_event_queries import (
    read_model_invocation_terminal_event_after,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.substrate.branes import (
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    Relation,
    RelationParticipant,
    RelationTargetType,
    relation_participants_payload,
)
from tests.support.models.inference_provider import (
    MODEL_PROVIDER_PLUGIN_ID,
    delegated_model_inputs,
    delegating_model_home,
    grant_model_infer,
)
from tests.support.substrate.home import sqlite_storage_provider


def create_model_provenance_relation(
    connection,
    *,
    relation_id: str,
    relation_type: str,
    participants: tuple[RelationParticipant, ...],
) -> Relation:
    """Build a canonical relation so endpoint diagnostics exercise their intended case."""
    event = SQLiteEventStore(connection).append(
        event_type=RELATION_CREATED_EVENT_TYPE,
        actor_id="test-user",
        source=RELATION_EVENT_SOURCE,
        payload={
            "relation_id": relation_id,
            "relation_type": relation_type,
            "weight": 1.0,
            "schema_version": 1,
            "participants": relation_participants_payload(participants),
        },
    )
    return SQLiteRelationStore(connection).create_relation(
        relation_id=relation_id,
        relation_type=relation_type,
        participants=participants,
        source_event_id=event.id,
    )


def delegated_model_relation_fixture(
    root: Path,
    *,
    request_text: str,
) -> tuple[Path, str, str]:
    app_home, source, _, _ = delegating_model_home(root, delegate_to_bound_model=True)
    grant_model_infer(app_home)
    grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

    traced = invoke_model_inference_with_trace(
        **delegated_model_inputs(app_home, source, request_text)
    )
    parent_request = traced.invocation_result.request_envelope
    assert parent_request is not None
    parent_terminal = read_model_invocation_terminal_event_after(
        storage_provider=sqlite_storage_provider(app_home),
        invocation_id=parent_request.invocation_id,
        after_sequence=0,
    )
    assert parent_terminal is not None
    traces = list_capability_invocation_traces(
        storage_provider=sqlite_storage_provider(app_home), home=app_home
    ).traces
    child_trace = traces[-2]
    return app_home, parent_terminal.event_id, child_trace.event_id


def assert_delegation_relation_participants(
    testcase: unittest.TestCase,
    relation: Relation,
    *,
    parent_event_id: str,
    child_trace_event_id: str,
) -> None:
    testcase.assertEqual(len(relation.participants), 3)
    testcase.assertEqual(
        relation.participants[:2],
        (
            RelationParticipant(
                role="parent_model_invocation_event",
                target_type=RelationTargetType.EVENT,
                target_id=parent_event_id,
                position=1,
            ),
            RelationParticipant(
                role="child_model_inference_trace_event",
                target_type=RelationTargetType.EVENT,
                target_id=child_trace_event_id,
                position=2,
            ),
        ),
    )
    intent = relation.participants[2]
    testcase.assertEqual(intent.role, "delegation_intent_event")
    testcase.assertIs(intent.target_type, RelationTargetType.EVENT)
    testcase.assertTrue(intent.target_id)
    testcase.assertEqual(intent.position, 3)
