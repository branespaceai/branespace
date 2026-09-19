from __future__ import annotations

import io
import tempfile
import unittest
from collections.abc import Iterator, Mapping
from contextlib import redirect_stderr, redirect_stdout, suppress
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocations.activity_secrets import (
    _ProviderActivityRejected,
    _ProviderActivitySecretGuard,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    invoke_provider_handler,
)
from branespace.app.services.governance.connection_context import RuntimeConnectionResolutionError
from branespace.app.services.governance.connection_context import queries as connection_queries
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

_CANARY = "runtime-secret-activity-canary"
_CALLER_PLUGIN_ID = "ai.example.activity_caller"
_CAPABILITY_NAME = "example.activity.invoke"
_CONNECTION_TYPE_ID = "ai.example.activity_provider.connection.v1"
_PROVIDER_ID = "ai.example.activity_provider.default"
_PROVIDER_PLUGIN_ID = "ai.example.activity_provider"


class ProviderActivitySecretMembraneTests(unittest.TestCase):
    def test_secret_scan_bounds_reject_before_retaining_over_limit_values(self) -> None:
        guard = _ProviderActivitySecretGuard(lambda _kind, _payload: None)
        with self.assertRaises(_ProviderActivityRejected):
            guard.record_revealed_secret("x" * ((16 * 1024) + 1))
        with self.assertRaises(_ProviderActivityRejected):
            guard.record_revealed_secret("must-not-be-retained-after-rejection")
        self.assertTrue(guard.rejected)
        self.assertEqual(guard.revealed_secret_values, frozenset())

        guard = _ProviderActivitySecretGuard(lambda _kind, _payload: None)
        for index in range(64):
            guard.record_revealed_secret(f"bounded-secret-{index}")
        with self.assertRaises(_ProviderActivityRejected):
            guard.record_revealed_secret("one-secret-too-many")
        self.assertTrue(guard.rejected)
        self.assertEqual(len(guard.revealed_secret_values), 64)
        self.assertNotIn("one-secret-too-many", guard.revealed_secret_values)

    def test_pending_text_rejects_new_secret_and_non_text_interleaving(self) -> None:
        emitted: list[tuple[str, dict[str, str]]] = []
        guard = _ProviderActivitySecretGuard(
            lambda kind, payload: emitted.append((kind, dict(payload)))
        )
        guard.record_revealed_secret(_CANARY + "-extended")
        guard.emit("output_text_delta", {"text": _CANARY})

        with self.assertRaises(_ProviderActivityRejected):
            guard.record_revealed_secret(_CANARY)

        self.assertTrue(guard.rejected)
        self.assertEqual(emitted, [])

        guard = _ProviderActivitySecretGuard(
            lambda kind, payload: emitted.append((kind, dict(payload)))
        )
        guard.record_revealed_secret(_CANARY)
        guard.emit("output_text_delta", {"text": "runtime-secret-activity-"})

        with self.assertRaises(_ProviderActivityRejected):
            guard.emit("status", {"message": "safe status"})

        self.assertTrue(guard.rejected)
        self.assertEqual(emitted, [])

    def test_safe_activity_is_forwarded_and_retained_context_is_revoked(self) -> None:
        emitted: list[tuple[str, dict[str, str]]] = []
        retained_context: list[Any] = []

        def handle(_request: Any, context: Any) -> dict[str, bool]:
            context.require_default_connection(_CONNECTION_TYPE_ID)
            context.emit_activity("output_text_delta", {"text": "Safe delta."})
            retained_context.append(context)
            return {"ok": True}

        result = self._invoke(handle=handle, emitted=emitted)

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(emitted, [("output_text_delta", {"text": "Safe delta."})])
        self.assertFalse(retained_context[0].activity_available)
        with self.assertRaises(RuntimeConnectionResolutionError) as error:
            retained_context[0].emit_activity(
                "output_text_delta",
                {"text": "late delta"},
            )
        self.assertEqual(str(error.exception), "provider activity unavailable")
        self.assertIsNone(error.exception.__cause__)
        self.assertEqual(emitted, [("output_text_delta", {"text": "Safe delta."})])

    def test_hostile_activity_scan_failure_stays_content_free_and_cannot_be_suppressed(
        self,
    ) -> None:
        emitted: list[tuple[str, dict[str, str]]] = []
        stdout = io.StringIO()
        stderr = io.StringIO()

        def handle(_request: Any, context: Any) -> dict[str, bool]:
            context.require_default_connection(_CONNECTION_TYPE_ID)
            with suppress(RuntimeError):
                context.emit_activity("output_text_delta", HostileActivityPayload())
            return {"provider_claimed_success": True}

        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = self._invoke(handle=handle, emitted=emitted)

        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(result.provider_error_type, "ProviderError")
        self.assertEqual(result.provider_error_reason, "provider_failed")
        self.assertIsNone(result.response_envelope)
        self.assertEqual(emitted, [])
        self.assertNotIn(_CANARY, repr(result))
        self.assertNotIn(_CANARY, stdout.getvalue())
        self.assertNotIn(_CANARY, stderr.getvalue())

    def test_secret_kind_and_suppressed_sink_failure_fail_the_invocation(self) -> None:
        cases = ("secret_kind", "sink_failure")
        for case in cases:
            with self.subTest(case=case):
                emitted: list[tuple[str, dict[str, str]]] = []
                stdout = io.StringIO()
                stderr = io.StringIO()

                def handle(
                    _request: Any,
                    context: Any,
                    *,
                    case: str = case,
                ) -> dict[str, bool]:
                    context.require_default_connection(_CONNECTION_TYPE_ID)
                    with suppress(RuntimeError):
                        context.emit_activity(
                            _CANARY if case == "secret_kind" else "output_text_delta",
                            {} if case == "secret_kind" else {"text": "Safe delta."},
                        )
                    return {"provider_claimed_success": True}

                def activity_sink(
                    kind: str,
                    payload: Mapping[str, Any],
                    *,
                    case: str = case,
                    emitted: list[tuple[str, dict[str, str]]] = emitted,
                ) -> None:
                    if case == "sink_failure":
                        raise MemoryError(_CANARY)
                    emitted.append((kind, dict(payload)))

                with redirect_stdout(stdout), redirect_stderr(stderr):
                    result = self._invoke(
                        handle=handle,
                        emitted=emitted,
                        activity_sink=activity_sink,
                    )

                self.assertEqual(result.invocation_state, "provider_failed")
                self.assertEqual(result.provider_error_type, "ProviderError")
                self.assertEqual(result.provider_error_reason, "provider_failed")
                self.assertIsNone(result.response_envelope)
                self.assertEqual(emitted, [])
                self.assertNotIn(_CANARY, repr(result))
                self.assertNotIn(_CANARY, stdout.getvalue())
                self.assertNotIn(_CANARY, stderr.getvalue())

    def test_invalid_final_response_discards_held_prefix(self) -> None:
        emitted: list[tuple[str, dict[str, str]]] = []

        def handle(_request: Any, context: Any) -> list[Any]:
            context.require_default_connection(_CONNECTION_TYPE_ID)
            context.emit_activity(
                "output_text_delta",
                {"text": "runtime-secret-activity-"},
            )
            return []

        result = self._invoke(handle=handle, emitted=emitted)

        self.assertEqual(result.invocation_state, "response_invalid")
        self.assertIsNone(result.response_envelope)
        self.assertEqual(emitted, [])

    def test_hostile_string_cannot_bypass_final_revealed_secret_scan(self) -> None:
        emitted: list[tuple[str, dict[str, str]]] = []

        def handle(_request: Any, context: Any) -> dict[str, str]:
            context.require_default_connection(_CONNECTION_TYPE_ID)
            return {"secret": HostileSecretString(_CANARY)}

        result = self._invoke(handle=handle, emitted=emitted)

        self.assertEqual(result.invocation_state, "response_invalid")
        self.assertIsNone(result.response_envelope)
        self.assertEqual(emitted, [])
        self.assertNotIn(_CANARY, repr(result))

    def _invoke(
        self,
        *,
        handle: Any,
        emitted: list[tuple[str, dict[str, str]]],
        revealed_secret_values: tuple[str, ...] = (_CANARY,),
        activity_sink: Any | None = None,
    ) -> Any:
        with tempfile.TemporaryDirectory() as tmpdir:
            preparation, request = _invocation_inputs(Path(tmpdir))
            secret_values = iter(revealed_secret_values)

            def reveal_secret(**kwargs: Any) -> object:
                kwargs["secret_value_recorder"](next(secret_values))
                return SimpleNamespace(connection_type_id=_CONNECTION_TYPE_ID)

            resolved_activity_sink = activity_sink
            if resolved_activity_sink is None:

                def record_activity(kind: str, payload: Mapping[str, Any]) -> None:
                    emitted.append((kind, dict(payload)))

                resolved_activity_sink = record_activity

            with patch.object(
                connection_queries,
                "_resolve_default_connection",
                side_effect=reveal_secret,
            ):
                return invoke_provider_handler(
                    preparation=preparation,
                    request_envelope=request,
                    handler_ref=ProviderHandlerReference(
                        provider_id=_PROVIDER_ID,
                        provider_plugin_id=_PROVIDER_PLUGIN_ID,
                        capability_name=_CAPABILITY_NAME,
                        handler=handle,
                    ),
                    plugin_source_roots=(),
                    vault=object(),
                    activity_sink=resolved_activity_sink,
                )


class HostileActivityPayload(Mapping[str, Any]):
    def __getitem__(self, key: str) -> Any:
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return iter(())

    def __len__(self) -> int:
        return 0

    def items(self) -> Any:
        raise MemoryError(_CANARY)


class HostileSecretString(str):
    def __contains__(self, _value: object) -> bool:
        return False


def _invocation_inputs(app_home: Path) -> tuple[Any, CapabilityInvocationRequestEnvelope]:
    request = CapabilityInvocationRequestEnvelope(
        invocation_id="provider-activity-secret-test",
        command_name="test provider activity",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        caller_plugin_id=_CALLER_PLUGIN_ID,
        capability_name=_CAPABILITY_NAME,
        requested_provider_id=_PROVIDER_ID,
        selected_provider_id=_PROVIDER_ID,
        selected_provider_plugin_id=_PROVIDER_PLUGIN_ID,
        selected_capability_name=_CAPABILITY_NAME,
        selected_risk_class="high",
        payload={},
    )
    return (
        SimpleNamespace(
            app_home=app_home,
            command_name=request.command_name,
            command_origin=request.command_origin,
            command_allowed=True,
            command_reason="test command allowed",
            caller_plugin_id=request.caller_plugin_id,
            capability_name=request.capability_name,
            requested_provider_id=request.requested_provider_id,
        ),
        request,
    )


if __name__ == "__main__":
    unittest.main()
