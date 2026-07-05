from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.model_inference.invocation_event_queries import (
    read_model_invocation_terminal_event_after,
)
from branespace.app.services.model_inference.invocation_events import (
    MODEL_RESPONSE_VALID_REASON,
    model_invocation_context_from_prepared,
    record_model_invocation_terminal_event,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore, read_latest_event_sequence
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
)
from tests.test_model_inference_invocation_events import (
    prepared_scoped_invocation,
)
from tests.test_model_inference_scoped_authority import (
    grant_scoped_model_infer,
    scoped_fixture,
)


class ModelInvocationTerminalEventQueryTests(unittest.TestCase):
    def test_completed_terminal_event_after_captured_sequence_returns_terminal_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None
            db_path = database_path(app_home)
            after_sequence = read_latest_event_sequence(db_path)

            completed = record_model_invocation_terminal_event(
                app_home=app_home,
                context=context,
                terminal_state="completed",
                terminal_reason=MODEL_RESPONSE_VALID_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

            result = read_model_invocation_terminal_event_after(
                db_path,
                invocation_id=context.invocation_id,
                after_sequence=after_sequence,
            )

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.event_id, completed.id)
        self.assertEqual(result.sequence, completed.sequence)
        self.assertEqual(result.event_type, MODEL_INVOCATION_COMPLETED_EVENT_TYPE)
        self.assertEqual(result.terminal_state, "completed")

    def test_after_sequence_and_different_invocation_id_return_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None
            db_path = database_path(app_home)

            completed = record_model_invocation_terminal_event(
                app_home=app_home,
                context=context,
                terminal_state="completed",
                terminal_reason=MODEL_RESPONSE_VALID_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

            after_result = read_model_invocation_terminal_event_after(
                db_path,
                invocation_id=context.invocation_id,
                after_sequence=completed.sequence,
            )
            different_invocation_result = read_model_invocation_terminal_event_after(
                db_path,
                invocation_id="other-invocation",
                after_sequence=0,
            )

        self.assertIsNone(after_result)
        self.assertIsNone(different_invocation_result)

    def test_malformed_terminal_event_payloads_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None
            db_path = database_path(app_home)
            after_sequence = read_latest_event_sequence(db_path)
            with closing(connect_database(db_path)) as connection:
                store = SQLiteEventStore(connection)
                store.append(
                    event_type=MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                    actor_id=context.caller_plugin_id,
                    source="test",
                    payload={
                        "invocation_id": context.invocation_id,
                        "terminal_state": "completed",
                    },
                )
                store.append(
                    event_type=MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                    actor_id=context.caller_plugin_id,
                    source=MODEL_INVOCATION_EVENT_SOURCE,
                    payload={
                        "invocation_id": context.invocation_id,
                        "terminal_state": "completed",
                        "response_data_persisted": True,
                    },
                )

            result = read_model_invocation_terminal_event_after(
                db_path,
                invocation_id=context.invocation_id,
                after_sequence=after_sequence,
            )

        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
