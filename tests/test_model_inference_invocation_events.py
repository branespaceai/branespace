from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.model_inference.invocation_events import (
    MODEL_RESPONSE_VALID_REASON,
    model_invocation_context_from_prepared,
    record_model_invocation_started_event,
    record_model_invocation_terminal_event,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import read_events_by_type
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.test_model_inference_invocation import model_request
from tests.test_model_inference_scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)


class ModelInferenceInvocationEventHelperTests(unittest.TestCase):
    def test_context_derives_metadata_from_prepared_scoped_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)

            context = model_invocation_context_from_prepared(prepared)

            self.assertIsNotNone(context)
            assert context is not None
            self.assertEqual(context.selected_model_id, "deterministic.echo")
            self.assertEqual(context.provider_class, "cloud_api")
            self.assertEqual(context.data_egress_class, "external_provider")
            self.assertEqual(context.authority_scope_schema_id, "model.infer.authority_scope.v1")
            self.assertTrue(context.authority_scope_digest.startswith("sha256:"))

    def test_started_and_terminal_events_are_appended_as_metadata_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None

            started = record_model_invocation_started_event(app_home=app_home, context=context)
            completed = record_model_invocation_terminal_event(
                app_home=app_home,
                context=context,
                terminal_state="completed",
                terminal_reason=MODEL_RESPONSE_VALID_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

            self.assertEqual(started.source, MODEL_INVOCATION_EVENT_SOURCE)
            self.assertEqual(completed.source, MODEL_INVOCATION_EVENT_SOURCE)
            events = read_events_by_type(
                database_path(app_home),
                event_types=(
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                ),
            )
            self.assertEqual(
                [event.event_type for event in events],
                [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_COMPLETED_EVENT_TYPE],
            )
            self.assertFalse(events[0].payload["payload_persisted"])
            self.assertFalse(events[1].payload["response_data_persisted"])
            self.assertEqual(events[1].payload["terminal_reason"], MODEL_RESPONSE_VALID_REASON)
            self.assertNotIn("prompt", str(events[0].payload))
            self.assertNotIn("scoped:", str(events[1].payload))


def prepared_scoped_invocation(app_home: Path, plugin_source_root: Path):
    from branespace.app.services.model_inference import prepare_model_inference_provider_invocation

    return prepare_model_inference_provider_invocation(
        home=app_home,
        caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=model_request("hello"),
        provider_id=SCOPED_MODEL_PROVIDER_ID,
        plugin_source_roots=(plugin_source_root,),
    )
