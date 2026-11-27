"""Assertions over the selected, durable pending-input reader and writer."""

import json
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.sessions.personal.storage import (
    PersonalExecutionStorage,
    personal_turn_session,
)


def assert_owned_queue_stage_acquires_input_graph_once_until_write(case):
    from branespace.data_layer.common.agent_custody.inputs import personal_reads
    from tests.integration.extensions.authorization.costs.portable_driver_calls import (
        PortableDriverCalls,
    )

    record = case.record()
    other = case.record(record.session_id)
    with case.transaction() as (_, store, __):
        store.put(record, content=case.input_content)
        store.put(other, content=case.input_content)
    execution = PersonalExecutionStorage(
        case.storage, expected_history=case.storage.expected_history
    )
    with personal_turn_session(execution) as current:
        store = current.session.personal_inputs.bound(current.principal_scope, current.scope)
        with patch.object(personal_reads, "_rows", wraps=personal_reads._rows) as graphs:
            case.assertEqual(store.sessions(), (record.session_id,))
            case.assertEqual(set(store.list(record.session_id)), {record, other})
            case.assertEqual(store.get(record.input_id), record)
            case.assertEqual(store.get(other.input_id), other)
            case.assertTrue(store._current_input(record))
            case.assertEqual(store.command(record), json.loads(case.input_content))
            case.assertEqual(graphs.call_count, 1)
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
            with meter.enabled(), meter.measure("advance"):
                changed = store.advance(record, state="dispatching")
            report = meter.report()
            case.assertTrue(report["valid"])
            # One conditional write and one canonical receipt, including when
            # the receipt and the writer's final admission share a statement.
            for operation in ("write_state", "acknowledge_state"):
                case.assertEqual(
                    sum(
                        row["method"] == "execute"
                        and any(site.endswith(":" + operation) for site in row["sites"])
                        for row in report["calls"]
                    ),
                    1,
                    operation,
                )
            case.assertEqual(changed, record.advance(state="dispatching"))
            case.assertEqual(store.get(record.input_id), changed)
            case.assertEqual(graphs.call_count, 1)
    with (
        personal_turn_session(execution, readonly=True) as current,
        current.session.personal_inputs.reader(current.principal_scope) as store,
        patch.object(personal_reads, "_rows", wraps=personal_reads._rows) as graphs,
    ):
        case.assertEqual(store.get(record.input_id), changed)
        case.assertEqual(graphs.call_count, 1)


def assert_direct_intake_acquires_routing_queue_and_schedule_in_a_single_call(case, *, root):
    from tests.integration.extensions.authorization.costs.portable_driver_calls import (
        PortableDriverCalls,
    )

    conversation = case.conversation()
    meter = PortableDriverCalls(root=root)
    with case.transaction() as (session, _store, scope), meter.enabled(), meter.measure("intake"):
        session.intake.require_direct_submission_available(conversation, "new-turn", scope=scope)
    calls = [
        call
        for call in meter.calls
        if call["method"] == "execute"
        and not call["driver_internal"]
        and any(site.endswith(":read_current_intake") for site in call["sites"])
    ]
    case.assertEqual(len(calls), 1)
    case.assertTrue(meter.report()["valid"])


def assert_input_graph_event_and_projection_are_atomic(case):
    record = case.record()
    with case.transaction() as (session, store, _):
        before = session.events.list_events()
        with (
            patch.object(
                session.relations, "create_relation", side_effect=RuntimeError("injected")
            ),
            case.assertRaises(RuntimeError),
        ):
            store.put(record, content=case.input_content)
        case.assertIsNone(store.get(record.input_id))
        case.assertIsNone(session.branes.get_brane(record.input_id))
        case.assertEqual(session.events.list_events(), before)
