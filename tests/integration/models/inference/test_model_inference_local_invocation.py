from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.governance.capabilities.invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.models.inference import (
    invoke_local_model_inference,
    local_model_inference_request_payload,
    local_model_inference_request_payload_from_text_blocks,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_events_by_type
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)
from tests.support.substrate.home import sqlite_storage_provider


class LocalModelInferenceInvocationTests(unittest.TestCase):
    def test_request_payload_builds_text_only_contract(self) -> None:
        payload = local_model_inference_request_payload(
            input_text="hello local",
            model_id="deterministic.echo",
        )

        self.assertEqual(
            payload,
            {
                "schema_version": 1,
                "input": [
                    {
                        "type": "text",
                        "text": "hello local",
                    },
                ],
                "generation": {},
                "model": {
                    "requested_model_id": "deterministic.echo",
                },
                "metadata": {},
            },
        )

    def test_request_payload_builds_multiple_text_blocks_contract(self) -> None:
        payload = local_model_inference_request_payload_from_text_blocks(
            input_text_blocks=("prior context", "submitted text"),
            model_id="deterministic.echo",
        )

        self.assertEqual(
            payload,
            {
                "schema_version": 1,
                "input": [
                    {
                        "type": "text",
                        "text": "prior context",
                    },
                    {
                        "type": "text",
                        "text": "submitted text",
                    },
                ],
                "generation": {},
                "model": {
                    "requested_model_id": "deterministic.echo",
                },
                "metadata": {},
            },
        )

    def test_request_payload_preserves_whitespace_only_and_padded_text(self) -> None:
        text_blocks = (" prior context", " \n\t ", "submitted text ")

        multiple = local_model_inference_request_payload_from_text_blocks(
            input_text_blocks=text_blocks,
            model_id="deterministic.echo",
        )
        single = local_model_inference_request_payload(
            input_text=" \n\t ",
            model_id="deterministic.echo",
        )

        self.assertEqual(
            tuple(block["text"] for block in multiple["input"]),
            text_blocks,
        )
        self.assertEqual(single["input"][0]["text"], " \n\t ")

    def test_request_payload_rejects_empty_multiple_text_blocks_without_echoing(self) -> None:
        invalid_cases = (
            (),
            ("",),
            ("valid", ""),
        )
        for input_text_blocks in invalid_cases:
            with self.subTest(input_text_blocks=input_text_blocks):
                with self.assertRaisesRegex(
                    ValueError,
                    "model input text blocks must be non-empty.",
                ) as raised:
                    local_model_inference_request_payload_from_text_blocks(
                        input_text_blocks=input_text_blocks,
                        model_id="deterministic.echo",
                    )

                self.assertNotIn("valid", str(raised.exception))

    def test_scoped_invocation_returns_text_outputs_and_metadata_only_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            result = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="hello local",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(result.trace_state, "recorded")
            self.assertEqual(result.caller_plugin_id, SCOPED_MODEL_CALLER_PLUGIN_ID)
            self.assertEqual(result.requested_provider_id, SCOPED_MODEL_PROVIDER_ID)
            self.assertEqual(result.selected_provider_id, SCOPED_MODEL_PROVIDER_ID)
            self.assertEqual(result.selected_model_id, "deterministic.echo")
            self.assertEqual(result.text_outputs, ("scoped: hello local",))
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

            traces = list_capability_invocation_traces(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            )
            trace = traces.traces[-1]
            self.assertEqual(trace.invocation_state, "succeeded")
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)

            events = read_events_by_type(
                database_path(app_home),
                event_types=(
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                ),
            )
            self.assertEqual(
                [event.event_type for event in events],
                [
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                ],
            )
            for event in events:
                self.assertFalse(event.payload["payload_persisted"])
                self.assertFalse(event.payload["response_data_persisted"])
                self.assertNotIn("hello local", str(event.payload))
                self.assertNotIn("scoped: hello local", str(event.payload))

    def test_scoped_authority_denial_returns_no_text_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)

            result = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="blocked local",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.invocation_state, "admission_denied")
            self.assertEqual(result.invocation_reason, "scoped model authority grant required")
            self.assertEqual(result.trace_state, "recorded")
            self.assertEqual(result.text_outputs, ())
            self.assertFalse(call_log_path.exists())

    def test_empty_text_is_rejected_before_model_path(self) -> None:
        with self.assertRaisesRegex(ValueError, "model input text must be non-empty."):
            invoke_local_model_inference(
                home=None,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(),
            )


if __name__ == "__main__":
    unittest.main()
