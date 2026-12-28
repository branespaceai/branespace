from __future__ import annotations

import argparse
import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.commands.agentic.capabilities import run_capability_invocations_invoke
from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
)
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
)

_CALLER_PLUGIN_ID = "ai.example.caller"
_PROVIDER_ID = "ai.example.construction_records.transform"
_UNSUPPORTED_REASON = (
    "construction.transform is not available through generic capability invocation."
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


if __name__ == "__main__":
    unittest.main()
