from __future__ import annotations

import argparse
import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.cli.commands.agentic.capabilities import run_capability_invocations_invoke
from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocation_envelopes import (
    prepare_capability_invocation_envelope,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
    inspect_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    commands as trace_commands,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    invoke_capability_provider_with_trace,
    trace_capability_provider_invocation_result,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
    invoke_capability_provider,
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.capabilities.invocations import (
    membrane as invocation_membrane,
)
from branespace.app.services.governance.capabilities.invocations import (
    queries as invocation_queries,
)
from branespace.app.services.governance.local_access.http_capability_invocations import (
    invoke_capability_from_local_http,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from tests.support.substrate.home import sqlite_storage_provider

_CALLER_PLUGIN_ID = "ai.example.caller"
_PROVIDER_ID = "ai.example.construction_records.transform"
_PROVIDER_PLUGIN_ID = "ai.example.construction_records"
_OTHER_CAPABILITY_NAME = "fixture.echo"
_UNSUPPORTED_REASON = (
    "construction.transform is not available through generic capability invocation."
)


def _prepared_invocation(
    *,
    preparation_capability_name: str,
    request_capability_name: str,
    selected_capability_name: str,
) -> PreparedCapabilityProviderInvocation:
    request = CapabilityInvocationRequestEnvelope(
        invocation_id="forged-construction-transform-invocation",
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        caller_plugin_id=_CALLER_PLUGIN_ID,
        capability_name=request_capability_name,
        requested_provider_id=_PROVIDER_ID,
        selected_provider_id=_PROVIDER_ID,
        selected_provider_plugin_id=_PROVIDER_PLUGIN_ID,
        selected_capability_name=selected_capability_name,
        selected_risk_class="high",
        payload={},
    )
    preparation = SimpleNamespace(
        app_home=Path("/must/not/be/used"),
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id=_CALLER_PLUGIN_ID,
        capability_name=preparation_capability_name,
        requested_provider_id=_PROVIDER_ID,
        preparation_state="ready",
        preparation_reason="ready",
        request_envelope=request,
    )
    return PreparedCapabilityProviderInvocation(
        preparation=preparation,
        request_envelope=request,
        response_envelope=None,
        plugin_source_roots=(),
    )


def _forged_result(
    *,
    result_capability_name: str,
    preparation_capability_name: str,
    request_capability_name: str,
    selected_capability_name: str,
) -> CapabilityProviderInvocationResult:
    prepared = _prepared_invocation(
        preparation_capability_name=preparation_capability_name,
        request_capability_name=request_capability_name,
        selected_capability_name=selected_capability_name,
    )
    return CapabilityProviderInvocationResult(
        app_home=Path("/must/not/be/inspected"),
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id=_CALLER_PLUGIN_ID,
        capability_name=result_capability_name,
        requested_provider_id=_PROVIDER_ID,
        invocation_state="succeeded",
        invocation_reason="forged",
        preparation=prepared.preparation,
        request_envelope=prepared.request_envelope,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


class ConstructionTransformGenericExclusionTests(unittest.TestCase):
    def test_exclusion_targets_only_the_exact_reserved_capability(self) -> None:
        self.assertEqual(
            generic_capability_invocation_unsupported_reason(
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME
            ),
            _UNSUPPORTED_REASON,
        )
        for neighboring_name in (
            "construction.transform.v2",
            "construction.transform.custom",
            "construction.transforms",
        ):
            with self.subTest(neighboring_name=neighboring_name):
                self.assertIsNone(
                    generic_capability_invocation_unsupported_reason(neighboring_name)
                )

    def test_cli_and_http_preflights_deny_before_admission(self) -> None:
        for command_origin in (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN):
            with (
                self.subTest(command_origin=command_origin),
                patch(
                    "branespace.app.services.governance.capabilities.invocation_preflights.queries."
                    "inspect_capability_admission"
                ) as admission,
            ):
                result = inspect_capability_invocation_preflight(
                    home=Path("/must/not/be/resolved"),
                    caller_plugin_id=_CALLER_PLUGIN_ID,
                    capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                    command_origin=command_origin,
                    provider_id=_PROVIDER_ID,
                )

            self.assertEqual(result.preflight_state, "command_denied")
            self.assertEqual(result.preflight_reason, _UNSUPPORTED_REASON)
            self.assertIsNone(result.app_home)
            admission.assert_not_called()

    def test_envelope_and_direct_invocation_deny_before_payload_or_runtime_work(self) -> None:
        with (
            patch(
                "branespace.app.services.governance.capabilities.invocation_envelopes.queries."
                "freeze_invocation_json_object"
            ) as freeze_payload,
            patch(
                "branespace.app.services.governance.capabilities.invocation_envelopes.queries."
                "inspect_capability_invocation_preflight"
            ) as preflight,
        ):
            envelope = prepare_capability_invocation_envelope(
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=" padded caller remains unvalidated ",
                capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=" padded provider remains unvalidated ",
            )

        with patch.object(
            invocation_queries,
            "prepare_capability_provider_invocation",
        ) as prepare:
            direct = invoke_capability_provider(
                storage_provider=object(),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=_PROVIDER_ID,
            )

        self.assertEqual(envelope.preparation_state, "command_denied")
        self.assertEqual(envelope.preparation_reason, _UNSUPPORTED_REASON)
        self.assertIsNone(envelope.payload_error)
        freeze_payload.assert_not_called()
        preflight.assert_not_called()
        self.assertEqual(direct.invocation_state, "command_denied")
        self.assertEqual(direct.invocation_reason, _UNSUPPORTED_REASON)
        self.assertIsNone(direct.app_home)
        prepare.assert_not_called()

    def test_preparation_denies_before_payload_freezing_or_runtime_loading(self) -> None:
        with (
            patch(
                "branespace.app.services.governance.capabilities.invocation_envelopes.queries."
                "freeze_invocation_json_object"
            ) as freeze_payload,
            patch(
                "branespace.app.services.governance.capabilities.admissions.queries."
                "load_plugin_runtime_providers"
            ) as load_runtime,
        ):
            prepared = prepare_capability_provider_invocation(
                storage_provider=object(),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=_PROVIDER_ID,
            )

        self.assertEqual(prepared.preparation.preparation_state, "command_denied")
        self.assertEqual(prepared.preparation.preparation_reason, _UNSUPPORTED_REASON)
        self.assertIsNone(prepared.request_envelope)
        freeze_payload.assert_not_called()
        load_runtime.assert_not_called()

    def test_public_and_raw_prepared_sinks_close_every_forged_identity(self) -> None:
        identity_cases = (
            (
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
            ),
        )
        for preparation_name, request_name, selected_name in identity_cases:
            prepared = _prepared_invocation(
                preparation_capability_name=preparation_name,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            with (
                self.subTest(
                    preparation_name=preparation_name,
                    request_name=request_name,
                    selected_name=selected_name,
                ),
                patch.object(invocation_queries, "load_plugin_runtime_providers") as load,
            ):
                public_result = invoke_prepared_capability_provider(prepared)
                raw_result = invocation_queries._invoke_untyped_prepared_capability_provider(
                    prepared,
                    revalidate=False,
                )

            for result in (public_result, raw_result):
                self.assertEqual(result.invocation_state, "command_denied")
                self.assertEqual(result.invocation_reason, _UNSUPPORTED_REASON)
                self.assertIsNone(result.app_home)
            load.assert_not_called()

    def test_handler_sink_closes_request_selected_and_handler_identities(self) -> None:
        handler_calls = 0

        def handler(_request: object) -> dict[str, bool]:
            nonlocal handler_calls
            handler_calls += 1
            return {"unexpected": True}

        identity_cases = (
            (
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
            ),
        )
        for request_name, selected_name, handler_name in identity_cases:
            prepared = _prepared_invocation(
                preparation_capability_name=_OTHER_CAPABILITY_NAME,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            handler_ref = ProviderHandlerReference(
                provider_id=_PROVIDER_ID,
                provider_plugin_id=_PROVIDER_PLUGIN_ID,
                capability_name=handler_name,
                handler=handler,
            )
            with (
                self.subTest(
                    request_name=request_name,
                    selected_name=selected_name,
                    handler_name=handler_name,
                ),
                patch.object(
                    invocation_membrane,
                    "default_secret_vault_registry",
                ) as vault_registry,
            ):
                result = invocation_queries.invoke_provider_handler(
                    preparation=prepared.preparation,
                    request_envelope=prepared.request_envelope,
                    handler_ref=handler_ref,
                    plugin_source_roots=(),
                    vault=None,
                )

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(result.invocation_reason, _UNSUPPORTED_REASON)
            vault_registry.assert_not_called()
        self.assertEqual(handler_calls, 0)

    def test_low_level_generic_membrane_closes_every_forged_identity(self) -> None:
        handler_calls = 0

        class EqualityEvasiveConstructionName(str):
            def __eq__(self, _other: object) -> bool:
                return False

        def handler(_request: object) -> dict[str, bool]:
            nonlocal handler_calls
            handler_calls += 1
            return {"unexpected": True}

        plain_identity_cases = (
            (
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
            ),
        )
        evasive_name = EqualityEvasiveConstructionName(CONSTRUCTION_TRANSFORM_CAPABILITY_NAME)
        evasive_identity_cases = tuple(
            tuple(evasive_name if index == selected else name for index, name in enumerate(case))
            for selected, case in enumerate(plain_identity_cases)
        )
        identity_cases = plain_identity_cases + evasive_identity_cases
        for preparation_name, request_name, selected_name, handler_name in identity_cases:
            prepared = _prepared_invocation(
                preparation_capability_name=preparation_name,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            handler_ref = ProviderHandlerReference(
                provider_id=_PROVIDER_ID,
                provider_plugin_id=_PROVIDER_PLUGIN_ID,
                capability_name=handler_name,
                handler=handler,
            )
            with self.subTest(
                preparation_name=preparation_name,
                request_name=request_name,
                selected_name=selected_name,
                handler_name=handler_name,
            ):
                result = invocation_queries._invoke_provider_handler_membrane(
                    preparation=prepared.preparation,
                    request_envelope=prepared.request_envelope,
                    handler_ref=handler_ref,
                    plugin_source_roots=(),
                    vault=None,
                )

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(result.invocation_reason, _UNSUPPORTED_REASON)
            self.assertIsNone(result.app_home)
        self.assertEqual(handler_calls, 0)

    def test_traced_cli_invocation_denies_before_provider_or_trace_work(self) -> None:
        with (
            patch.object(trace_commands, "invoke_capability_provider") as invoke,
            patch.object(
                trace_commands,
                "trace_capability_provider_invocation_result",
            ) as trace,
        ):
            result = invoke_capability_provider_with_trace(
                storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=_PROVIDER_ID,
            )

        self.assertEqual(result.invocation_result.invocation_state, "command_denied")
        self.assertEqual(result.invocation_result.invocation_reason, _UNSUPPORTED_REASON)
        self.assertEqual(result.trace_state, "skipped")
        invoke.assert_not_called()
        trace.assert_not_called()

    def test_trace_sinks_close_every_nested_identity_before_database_work(self) -> None:
        identity_cases = (
            (
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
            ),
        )
        for result_name, preparation_name, request_name, selected_name in identity_cases:
            forged = _forged_result(
                result_capability_name=result_name,
                preparation_capability_name=preparation_name,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            with (
                self.subTest(
                    result_name=result_name,
                    preparation_name=preparation_name,
                    request_name=request_name,
                    selected_name=selected_name,
                ),
                patch.object(trace_commands, "connection_storage") as connection_storage,
                patch.object(trace_commands, "record_trace_event") as record_trace,
            ):
                traced = trace_capability_provider_invocation_result(forged)

            self.assertEqual(traced.invocation_result.invocation_state, "command_denied")
            self.assertEqual(traced.invocation_result.invocation_reason, _UNSUPPORTED_REASON)
            self.assertEqual(traced.trace_state, "skipped")
            connection_storage.assert_not_called()
            record_trace.assert_not_called()

        forged = _forged_result(
            result_capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
            preparation_capability_name=_OTHER_CAPABILITY_NAME,
            request_capability_name=_OTHER_CAPABILITY_NAME,
            selected_capability_name=_OTHER_CAPABILITY_NAME,
        )
        with self.assertRaisesRegex(ValueError, "dedicated atomic trace path"):
            trace_commands.record_trace_event(forged)
        with self.assertRaisesRegex(ValueError, "dedicated atomic trace path"):
            trace_commands.trace_payload_from_result(forged)

    def test_cli_denies_before_parsing_an_unsupported_payload(self) -> None:
        args = argparse.Namespace(
            home=Path("/must/not/be/resolved"),
            caller_plugin_id=_CALLER_PLUGIN_ID,
            capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
            provider_id=_PROVIDER_ID,
            payload_json='{"must-not-be-parsed":',
            plugin_source_roots=(Path("/must/not/be/inspected"),),
        )
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            redirect_stdout(stdout),
            redirect_stderr(stderr),
            patch(
                "branespace.app.cli.commands.agentic.capabilities.json.loads",
                side_effect=AssertionError("payload JSON must not be parsed"),
            ) as parse_payload,
            patch(
                "branespace.app.cli.commands.agentic.capabilities.plugin_source_roots_from_args",
                side_effect=AssertionError("plugin roots must not be inspected"),
            ) as source_roots,
        ):
            from branespace.app.services.governance.capabilities.invocation_traces import (
                invoke_capability_provider_with_trace,
            )

            code = run_capability_invocations_invoke(
                args,
                invoker=partial(invoke_capability_provider_with_trace, storage_provider=object()),
            )

        self.assertEqual(code, 0)
        self.assertEqual(stderr.getvalue(), "")
        self.assertIn("Capability invocation: command_denied", stdout.getvalue())
        self.assertIn(_UNSUPPORTED_REASON, stdout.getvalue())
        self.assertNotIn("must-not-be-parsed", stdout.getvalue())
        parse_payload.assert_not_called()
        source_roots.assert_not_called()

    def test_local_http_denies_before_preparation_or_idempotency(self) -> None:
        with (
            patch(
                "branespace.app.services.governance.local_access.http_capability_invocations.commands."
                "prepare_local_http_capability_provider_invocation"
            ) as prepare,
            patch(
                "branespace.app.services.governance.local_access.http_capability_invocations.commands."
                "reserve_command_idempotency"
            ) as reserve,
        ):
            result = invoke_capability_from_local_http(
                home=Path("/must/not/be/resolved"),
                authority_scope="must-not-be-processed",
                idempotency_key="must-not-be-reserved",
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                payload=object(),
                provider_id=_PROVIDER_ID,
                storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
            )

        self.assertEqual(result.result_state, "command_denied")
        self.assertEqual(result.result_reason, _UNSUPPORTED_REASON)
        self.assertIsNone(result.idempotency_state)
        self.assertIsNone(result.invocation_state)
        prepare.assert_not_called()
        reserve.assert_not_called()


if __name__ == "__main__":
    unittest.main()
