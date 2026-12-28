from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.capabilities.invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
    LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
    inspect_capability_invocation_preflight,
    inspect_local_http_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocations import invoke_capability_provider
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    PLUGIN_SOURCE_ROOT,
    activate_probe,
    remove_canonical_grant_projection,
)
from tests.support.substrate.home import initialized_home


def _inspect(
    home: Path,
    *,
    caller_plugin_id: str = CALLER_PLUGIN_ID,
    capability_name: str = CAPABILITY_NAME,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
    **options,
):
    result = inspect_capability_invocation_preflight(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        plugin_source_roots=plugin_source_roots,
        **options,
    )
    runtime = result.runtime_loading_result
    if runtime is not None and runtime is not options.get("runtime_loading_result"):
        runtime.close()
    return result


class CapabilityInvocationPreflightTests(unittest.TestCase):
    def test_computer_artifact_acquisition_requires_its_dedicated_approval_route(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / "uninitialized"
            for origin in (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN):
                with self.subTest(origin=origin):
                    values = {
                        "home": home,
                        "caller_plugin_id": CALLER_PLUGIN_ID,
                        "capability_name": "computer.artifact.acquire",
                        "command_origin": origin,
                        "provider_id": "ai.example.computer.acquire",
                    }
                    preflight = inspect_capability_invocation_preflight(**values)
                    self.assertEqual(preflight.preflight_state, "command_denied")
                    result = invoke_capability_provider(
                        storage_provider=object(),
                        **values,
                        payload={"schema_version": 1, "path": "/synthetic/image.png"},
                    )
                    self.assertEqual(result.invocation_state, "command_denied")
                    self.assertIn("generic capability invocation", result.invocation_reason)
                    self.assertFalse(home.exists())

    def test_local_http_model_infer_is_denied_before_admission_or_home_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            with patch(
                "branespace.app.services.governance.capabilities.invocation_preflights.queries."
                "inspect_capability_admission"
            ) as inspect_admission:
                result = inspect_local_http_capability_invocation_preflight(
                    home=app_home,
                    caller_plugin_id="fixture.model.caller",
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    provider_id="fixture.model.provider",
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertFalse(result.command_allowed)
            self.assertEqual(result.preflight_state, "command_denied")
            self.assertEqual(
                result.preflight_reason,
                LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
            )
            self.assertIsNone(result.admission_state)
            self.assertEqual(result.provider_count, 0)
            inspect_admission.assert_not_called()
            self.assertFalse(app_home.exists())

    def test_disallowed_origin_is_command_denied_before_home_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = _inspect(app_home, command_origin="remote.http")

            self.assertIsNone(result.app_home)
            self.assertEqual(result.command_name, CAPABILITY_INVOCATION_COMMAND)
            self.assertEqual(result.command_origin, "remote.http")
            self.assertFalse(result.command_allowed)
            self.assertEqual(
                result.command_reason,
                "command kernel.capability_invocations.invoke is not allowed "
                "from origin remote.http.",
            )
            self.assertEqual(result.preflight_state, "command_denied")
            self.assertEqual(result.preflight_reason, result.command_reason)
            self.assertIsNone(result.admission_state)
            self.assertIsNone(result.admission_reason)
            self.assertIsNone(result.database_error)
            self.assertEqual(result.provider_count, 0)
            self.assertEqual(result.providers, ())
            self.assertIsNone(result.handler_ready)
            self.assertIsNone(result.selected_provider_handler_registered)
            self.assertEqual(result.provider_handler_count, 0)
            self.assertFalse(app_home.exists())

    def test_grant_read_failure_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = activate_probe(initialized_home(Path(tmpdir)))
            remove_canonical_grant_projection(
                app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                risk_class="low",
            )

            result = _inspect(app_home)

            self.assertEqual(result.preflight_state, "unavailable")
            self.assertEqual(result.admission_state, "unavailable")
            self.assertIsNotNone(result.grant_read_error)
            self.assertEqual(
                result.grant_read_error,
                "Permission grants contradict canonical authority or are unavailable.",
            )
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.permission_allowed)


if __name__ == "__main__":
    unittest.main()
