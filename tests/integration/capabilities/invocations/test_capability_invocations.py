from __future__ import annotations

import io
import math
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from branespace.app.services.governance.capabilities.invocations import (
    invoke_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.capabilities.invocations import (
    queries as invocation_queries,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    PLUGIN_SOURCE_ROOT,
)
from tests.support.capabilities.invocation import (
    InvocationRecordingVault,
    context_invocation_inputs,
)
from tests.support.substrate.home import (
    sqlite_storage_provider,
)


class CapabilityProviderInvocationTests(unittest.TestCase):
    def test_context_aware_provider_activity_rejects_exact_and_split_revealed_secret(
        self,
    ) -> None:
        canary = "runtime-secret-canary"
        cases = (
            (
                "safe",
                ("Safe upstream fragment. ", "Still safe."),
                "succeeded",
                [
                    ("output_text_delta", {"text": "Safe upstream fragment. "}),
                    ("output_text_delta", {"text": "Still safe."}),
                ],
            ),
            (
                "safe_prefix_flush",
                ("Safe runtime-secret-",),
                "succeeded",
                [
                    ("output_text_delta", {"text": "Safe "}),
                    ("output_text_delta", {"text": "runtime-secret-"}),
                ],
            ),
            ("exact", (canary,), "provider_failed", []),
            ("split", ("runtime-secret-", "canary"), "provider_failed", []),
        )
        for label, fragments, expected_state, expected_activity in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmpdir:
                inputs = context_invocation_inputs(Path(tmpdir), activity_text_fragments=fragments)
                vault = InvocationRecordingVault({"env:OPENAI_API_KEY": canary})
                emitted: list[tuple[str, dict[str, str]]] = []
                prepared = prepare_capability_provider_invocation(**inputs, vault=vault)
                stdout = io.StringIO()
                stderr = io.StringIO()

                try:
                    with redirect_stdout(stdout), redirect_stderr(stderr):
                        result = invocation_queries._invoke_untyped_prepared_capability_provider(
                            prepared,
                            activity_sink=lambda kind, payload, emitted=emitted: emitted.append(
                                (kind, dict(payload))
                            ),
                        )
                finally:
                    if prepared.runtime_loading_result is not None:
                        prepared.runtime_loading_result.close()

            self.assertEqual(result.invocation_state, expected_state)
            self.assertEqual(emitted, expected_activity)
            self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
            self.assertNotIn(canary, repr(result))
            self.assertNotIn(canary, repr(emitted))
            self.assertNotIn(canary, stdout.getvalue())
            self.assertNotIn(canary, stderr.getvalue())

    def test_context_aware_provider_exception_type_name_cannot_leak_revealed_secret(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            inputs = context_invocation_inputs(
                Path(tmpdir), raises_exception_type_named_revealed_secret=True
            )
            vault = InvocationRecordingVault({"env:OPENAI_API_KEY": "runtime-secret"})

            result = invoke_capability_provider(**inputs, vault=vault)

        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
        self.assertNotIn("runtime-secret", result.provider_error_type or "")
        self.assertEqual(result.provider_error_type, "ProviderError")
        self.assertEqual(
            result.provider_error_reason,
            "provider_failed",
        )
        self.assertEqual(
            result.invocation_reason,
            "provider handler raised an exception.",
        )
        self.assertNotIn("runtime-secret", result.provider_error_reason or "")
        self.assertNotIn("runtime-secret", result.invocation_reason)
        self.assertNotIn("runtime-secret", repr(result))

    def test_payload_invalid_short_circuits_before_home_resolution_and_runtime_loading(
        self,
    ) -> None:
        invalid_payloads = (
            [],
            "text",
            1,
            True,
            None,
            {1: "non-string-key"},
            {"bad": math.nan},
            {"bad": object()},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=repr(payload)), tempfile.TemporaryDirectory() as tmpdir:
                app_home = Path(tmpdir) / ".branespace"

                result = invoke_capability_provider(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=payload,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

                self.assertEqual(result.invocation_state, "payload_invalid")
                self.assertIsNotNone(result.preparation)
                self.assertIsNone(result.request_envelope)
                self.assertIsNone(result.response_envelope)
                self.assertFalse(app_home.exists())


if __name__ == "__main__":
    unittest.main()
