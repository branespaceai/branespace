from __future__ import annotations

import tempfile
import unittest
from collections.abc import Iterator, Mapping
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.models.embedding import commands as model_embedding_commands
from branespace.app.services.models.embedding import (
    grant_model_embedding_authority,
    invoke_model_embedding,
    invoke_model_embedding_with_trace,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    ScopedPermissionGrantReadError,
)
from branespace.data_layer.sqlite.substrate.events.store import read_events_by_type
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingRequest
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_AUTHORITY_DENIED_REASON,
    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    build_model_embedding_fixture,
    model_embedding_request,
)


class ModelEmbeddingAdversarialBoundaryTests(unittest.TestCase):
    def test_changed_model_between_shallow_selection_and_freeze_never_reaches_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            _grant_embedding_authority(fixture)
            payload = _SwitchingModelRequest(
                authorized_model_id=FIXTURE_MODEL_ID,
                frozen_model_id="deterministic.embed.unauthorized.v1",
            )

            result = _invoke_embedding_with_trace(fixture, payload=payload)

            self.assertEqual(result.invocation_result.invocation_state, "admission_denied")
            self.assertIsNone(result.invocation_result.response_envelope)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(_embedding_event_types(fixture.app_home), ())

    def test_early_unrouted_secret_ref_shaped_selectors_are_never_generically_traced(
        self,
    ) -> None:
        caller_selector = "os:caller-selector-regression-7b4d"
        provider_selector = "env:provider-selector-regression-7b4d"
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))

            result = invoke_model_embedding_with_trace(
                home=fixture.app_home,
                caller_plugin_id=caller_selector,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_embedding_request("must remain transient"),
                provider_id=provider_selector,
                plugin_source_roots=(fixture.plugin_source_root,),
            )

            self.assertIn(result.invocation_result.invocation_state, {"not_routed", "unavailable"})
            self.assertEqual(result.trace_state, "skipped")
            self.assertIsNone(result.trace_event_id)
            self.assertIsNone(result.trace_event_sequence)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                read_events_by_type(
                    database_path(fixture.app_home),
                    event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,),
                ),
                (),
            )
            database_bytes = database_path(fixture.app_home).read_bytes()
            self.assertNotIn(caller_selector.encode("utf-8"), database_bytes)
            self.assertNotIn(provider_selector.encode("utf-8"), database_bytes)

    def test_post_start_runtime_and_grant_read_uncertainty_are_unavailable_and_sanitized(
        self,
    ) -> None:
        cases = ("runtime", "grant_read")
        for uncertainty in cases:
            with self.subTest(uncertainty=uncertainty), tempfile.TemporaryDirectory() as tmpdir:
                fixture = build_model_embedding_fixture(Path(tmpdir))
                _grant_embedding_authority(fixture)
                private_error = f"env:{uncertainty}-private-regression-9e2a"

                if uncertainty == "runtime":
                    uncertainty_patch = patch.object(
                        model_embedding_commands,
                        "load_plugin_runtime_providers",
                        side_effect=RuntimeError(private_error),
                    )
                else:
                    original_read = model_embedding_commands.read_scoped_permission_grants
                    read_count = 0

                    def fail_second_grant_read(
                        *args,
                        _private_error=private_error,
                        _original_read=original_read,
                        **kwargs,
                    ):
                        nonlocal read_count
                        read_count += 1
                        if read_count == 2:
                            raise ScopedPermissionGrantReadError(_private_error)
                        return _original_read(*args, **kwargs)

                    uncertainty_patch = patch.object(
                        model_embedding_commands,
                        "read_scoped_permission_grants",
                        side_effect=fail_second_grant_read,
                    )

                with uncertainty_patch:
                    result = _invoke_embedding_with_trace(
                        fixture,
                        payload=model_embedding_request("post-start uncertainty"),
                    )

                invocation = result.invocation_result
                self.assertEqual(invocation.invocation_state, "unavailable")
                self.assertEqual(
                    invocation.invocation_reason,
                    MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
                )
                self.assertNotEqual(
                    invocation.invocation_reason,
                    MODEL_EMBEDDING_AUTHORITY_DENIED_REASON,
                )
                self.assertIsNone(invocation.response_envelope)
                self.assertEqual(fixture.provider_call_count, 0)

                events = read_events_by_type(
                    database_path(fixture.app_home),
                    event_types=(
                        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                        MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                    ),
                )
                self.assertEqual(
                    tuple(event.event_type for event in events),
                    (
                        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                        MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                    ),
                )
                self.assertEqual(
                    events[-1].payload["terminal_reason"],
                    MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
                )
                self.assertNotEqual(
                    events[-1].payload["terminal_reason"],
                    MODEL_EMBEDDING_AUTHORITY_DENIED_REASON,
                )
                self.assertNotIn(private_error, repr(result))
                self.assertNotIn(private_error, repr(events))
                self.assertNotIn(
                    private_error.encode("utf-8"),
                    database_path(fixture.app_home).read_bytes(),
                )

    def test_none_provider_id_fails_closed_before_routing_or_payload_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            with (
                patch.object(
                    model_embedding_commands,
                    "inspect_capability_admission",
                ) as inspect_admission,
                patch.object(ModelEmbeddingRequest, "from_payload") as validate_request,
            ):
                result = invoke_model_embedding(
                    home=fixture.app_home,
                    caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=object(),
                    provider_id=None,
                    plugin_source_roots=(fixture.plugin_source_root,),
                )

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertIsNone(result.app_home)
            self.assertIsNone(result.requested_provider_id)
            self.assertIsNone(result.response_envelope)
            inspect_admission.assert_not_called()
            validate_request.assert_not_called()
            self.assertEqual(fixture.provider_call_count, 0)


class _SwitchingModelRequest(Mapping[str, object]):
    """Expose one model to shallow selection and another to JSON snapshotting."""

    def __init__(self, *, authorized_model_id: str, frozen_model_id: str) -> None:
        self._authorized_model_id = authorized_model_id
        self._frozen_model_id = frozen_model_id
        self._model_reads = 0
        self._payload = model_embedding_request("stateful mapping boundary")

    def __getitem__(self, key: str) -> object:
        if key == "model":
            self._model_reads += 1
            model_id = (
                self._authorized_model_id if self._model_reads == 1 else self._frozen_model_id
            )
            return {"requested_model_id": model_id}
        return self._payload[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._payload)

    def __len__(self) -> int:
        return len(self._payload)


def _grant_embedding_authority(fixture) -> None:
    grant_model_embedding_authority(
        storage_provider=select_core_storage(fixture.app_home).conversation_storage(),
        home=fixture.app_home,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.plugin_source_root,),
        actor_id="test-user",
    )


def _invoke_embedding_with_trace(fixture, *, payload):
    return invoke_model_embedding_with_trace(
        home=fixture.app_home,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=payload,
        provider_id=FIXTURE_PROVIDER_ID,
        plugin_source_roots=(fixture.plugin_source_root,),
    )


def _embedding_event_types(app_home: Path) -> tuple[str, ...]:
    return tuple(
        event.event_type
        for event in read_events_by_type(
            database_path(app_home),
            event_types=(
                MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                MODEL_EMBEDDING_FAILED_EVENT_TYPE,
            ),
        )
    )


if __name__ == "__main__":
    unittest.main()
