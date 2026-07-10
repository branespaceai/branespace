from __future__ import annotations

import tempfile
import threading
import unittest
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.conversations.model_capability_causality as causality_service
from branespace.app.services.conversations import (
    ConversationCommandError,
    record_model_capability_request_causality,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import read_relations_for_target
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    model_invocation_terminal_payload,
)
from tests.test_conversation_model_turns import (
    CONVERSATION_PLUGIN_SOURCE_ROOT,
    write_stale_core_conversations_manifest,
)


class ModelCapabilityRequestCausalityTests(unittest.TestCase):
    def test_missing_command_origin_fails_before_home_or_database_work(self) -> None:
        for command_origin in (None, ""):
            with (
                self.subTest(command_origin=command_origin),
                patch.object(causality_service, "resolve_home") as resolve_home,
                self.assertRaisesRegex(
                    ConversationCommandError,
                    "conversation command is not allowed from this origin.",
                ),
            ):
                record_model_capability_request_causality(
                    home=Path("/unused"),
                    plugin_source_roots=(),
                    model_invocation_event_id="unused-model-event",
                    capability_invocation_trace_event_id="unused-trace-event",
                    command_origin=command_origin,
                )
            resolve_home.assert_not_called()

    def test_record_model_capability_request_creates_event_to_event_relation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)

            result = record_model_capability_request_causality(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=model_event.id,
                limit=10,
            )

        self.assertEqual(result.state, "created")
        self.assertEqual(
            result.command_name,
            "kernel.conversations.record_model_capability_request",
        )
        self.assertEqual(result.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(
            result.relation_type,
            "core.model_invocation.requested_capability_invocation",
        )
        self.assertEqual(result.model_invocation_event_id, model_event.id)
        self.assertEqual(result.model_invocation_event_type, MODEL_INVOCATION_COMPLETED_EVENT_TYPE)
        self.assertEqual(result.model_invocation_id, "model-invocation-1")
        self.assertEqual(result.selected_model_id, "deterministic.echo")
        self.assertEqual(result.capability_invocation_trace_event_id, trace_event.id)
        self.assertEqual(result.trace_event_type, CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)
        self.assertEqual(result.trace_invocation_id, "capability-invocation-1")
        self.assertEqual(result.trace_invocation_state, "succeeded")
        self.assertEqual(result.trace_capability_name, "fixture.search")
        self.assertEqual(len(relations), 1)
        relation = relations[0]
        self.assertEqual(relation.id, result.relation_id)
        self.assertEqual(relation.relation_type, result.relation_type)
        self.assertEqual(
            [
                (
                    participant.role,
                    participant.target_type.value,
                    participant.target_id,
                    participant.position,
                )
                for participant in relation.participants
            ],
            [
                ("model_invocation_event", "event", model_event.id, 1),
                ("capability_invocation_event", "event", trace_event.id, 2),
            ],
        )
        self.assertNotIn("private model output", repr(result))
        self.assertNotIn("private capability result", repr(result))

    def test_record_model_capability_request_is_idempotent_for_same_event_pair(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)

            first = record_model_capability_request_causality(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            second = record_model_capability_request_causality(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=model_event.id,
                limit=10,
            )

        self.assertEqual(first.state, "created")
        self.assertEqual(second.state, "found")
        self.assertEqual(second.relation_id, first.relation_id)
        self.assertEqual([relation.id for relation in relations], [first.relation_id])

    def test_concurrent_record_model_capability_request_is_idempotent_for_same_event_pair(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            original_find = causality_service.find_existing_model_capability_request_relation
            barrier = threading.Barrier(2)
            results = []
            errors = []

            def blocking_find(**kwargs):
                relation = original_find(**kwargs)
                if relation is None:
                    barrier.wait(timeout=10)
                return relation

            def record() -> None:
                try:
                    results.append(
                        record_model_capability_request_causality(
                            home=app_home,
                            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                            model_invocation_event_id=model_event.id,
                            capability_invocation_trace_event_id=trace_event.id,
                            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        )
                    )
                except Exception as exc:  # pragma: no cover - surfaced below
                    errors.append(exc)

            with patch.object(
                causality_service,
                "find_existing_model_capability_request_relation",
                side_effect=blocking_find,
            ):
                threads = tuple(threading.Thread(target=record) for _ in range(2))
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(timeout=10)

            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=model_event.id,
                limit=10,
            )

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(sorted(result.state for result in results), ["created", "found"])
        self.assertEqual({result.relation_id for result in results}, {relations[0].id})
        self.assertEqual(len(relations), 1)

    def test_missing_model_event_creates_no_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            trace_event = append_capability_trace_event(app_home)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "model invocation event was not found",
            ):
                record_model_capability_request_causality(
                    home=app_home,
                    plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                    model_invocation_event_id="missing-model-event",
                    capability_invocation_trace_event_id=trace_event.id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=trace_event.id,
                limit=10,
            )

        self.assertEqual(relations, ())

    def test_failed_model_event_creates_no_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="failed")
            trace_event = append_capability_trace_event(app_home)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "expected kernel.model.invocation.completed",
            ):
                record_model_capability_request_causality(
                    home=app_home,
                    plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                    model_invocation_event_id=model_event.id,
                    capability_invocation_trace_event_id=trace_event.id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=model_event.id,
                limit=10,
            )

        self.assertEqual(relations, ())

    def test_malformed_model_event_creates_no_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_event(
                app_home,
                event_type=MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                source=MODEL_INVOCATION_EVENT_SOURCE,
                payload={"schema_version": 1, "terminal_reason": "private model output"},
            )
            trace_event = append_capability_trace_event(app_home)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "model invocation event is invalid",
            ) as raised:
                record_model_capability_request_causality(
                    home=app_home,
                    plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                    model_invocation_event_id=model_event.id,
                    capability_invocation_trace_event_id=trace_event.id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=model_event.id,
                limit=10,
            )

        self.assertEqual(relations, ())
        self.assertNotIn("private model output", str(raised.exception))

    def test_stale_source_contract_creates_no_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            stale_source_root = write_stale_core_conversations_manifest(root)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "core conversations source contract is unavailable",
            ):
                record_model_capability_request_causality(
                    home=app_home,
                    plugin_source_roots=(stale_source_root,),
                    model_invocation_event_id=model_event.id,
                    capability_invocation_trace_event_id=trace_event.id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=model_event.id,
                limit=10,
            )

        self.assertEqual(relations, ())


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def append_model_invocation_event(app_home: Path, *, terminal_state: str):
    return append_event(
        app_home,
        event_type=f"kernel.model.invocation.{terminal_state}",
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=model_invocation_terminal_payload(
            invocation_id="model-invocation-1",
            caller_plugin_id="ai.branespace.fixture.caller",
            capability_name="model.infer",
            selected_provider_id="ai.branespace.fixture.model.default",
            selected_provider_plugin_id="ai.branespace.fixture.model",
            selected_model_id="deterministic.echo",
            request_schema_id=MODEL_INFER_REQUEST_SCHEMA_ID,
            response_schema_id=MODEL_INFER_RESPONSE_SCHEMA_ID,
            provider_class="local",
            data_egress_class="local",
            connection_type_id=None,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope_digest=(
                "sha256:1111111111111111111111111111111111111111111111111111111111111111"
            ),
            terminal_state=terminal_state,
            terminal_reason=f"{terminal_state}.for_test",
            provider_error_type="provider_failed" if terminal_state == "failed" else None,
            provider_error_reason="for_test" if terminal_state == "failed" else None,
            response_error=None,
            usage_summary={},
            provider_trace_summary={},
            payload_persisted=False,
            response_data_persisted=False,
        ),
    )


def append_capability_trace_event(app_home: Path):
    return append_event(
        app_home,
        event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
        payload=capability_invocation_trace_payload(
            invocation_id="capability-invocation-1",
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            caller_plugin_id="ai.branespace.fixture.caller",
            capability_name="fixture.search",
            requested_provider_id="fixture.search.default",
            selected_provider_id="fixture.search.default",
            selected_provider_plugin_id="ai.branespace.fixture.search",
            selected_capability_name="fixture.search",
            selected_risk_class="low",
            invocation_state="succeeded",
            invocation_reason="provider handler returned a JSON object.",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        ),
    )


def append_event(
    app_home: Path,
    *,
    event_type: str,
    source: str,
    payload: Mapping[str, object],
):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).append(
            event_type=event_type,
            actor_id="test",
            source=source,
            payload=dict(payload),
        )


if __name__ == "__main__":
    unittest.main()
