from __future__ import annotations

import fnmatch
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.capabilities.invocation_preflights import (
    GENERIC_AGENT_RUN_UNSUPPORTED_REASON,
)
from branespace.app.services.governance.capabilities.invocations import (
    invoke_capability_provider,
)
from branespace.app.services.governance.capabilities.invocations import (
    queries as invocation_queries,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
)
from tests.support.capabilities.generic_exclusions import GenericInvocationFixture
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

_INVOCATION = GenericInvocationFixture(
    invocation_id="forged-agent-invocation",
    caller_plugin_id="ai.example.caller",
    provider_id="ai.example.agent",
    provider_plugin_id="ai.example.agent_plugin",
)


class AgentRunGenericExclusionTests(unittest.TestCase):
    def test_wheel_package_configuration_excludes_tests_and_proof_module(self) -> None:
        pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        setuptools_config = pyproject["tool"]["setuptools"]
        package_patterns = tuple(setuptools_config["packages"]["find"]["include"])

        self.assertEqual(package_patterns, ("branespace*",))
        self.assertFalse(any(fnmatch.fnmatchcase("tests", pattern) for pattern in package_patterns))
        self.assertFalse(
            any(
                fnmatch.fnmatchcase("tests.system.agents.runs.dynamic_callbacks.proof", pattern)
                for pattern in package_patterns
            )
        )
        self.assertNotIn("py-modules", setuptools_config)
        expected_data = {
            "branespace.app.services.onboarding": ["provider_policy.json"],
            "branespace.data_layer.sqlite.migrations": ["**/*.sql"],
        }
        for backend in ("postgresql", "mysql", "sqlserver", "oracle"):
            expected_data[f"branespace.data_layer.{backend}.migrations"] = ["**/*.sql"]
            expected_data[f"branespace.data_layer.{backend}.database"] = ["*.json"]
        self.assertEqual(setuptools_config["package-data"], expected_data)

    def test_raw_untyped_executor_rejects_forged_ready_agent_preparation(self) -> None:
        prepared = _INVOCATION.prepared(preparation_capability_name=AGENT_RUN_CAPABILITY_NAME)

        with patch.object(invocation_queries, "load_plugin_runtime_providers") as load_runtime:
            result = invocation_queries._invoke_untyped_prepared_capability_provider(
                prepared,
                revalidate=False,
            )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertEqual(result.invocation_reason, GENERIC_AGENT_RUN_UNSUPPORTED_REASON)
        load_runtime.assert_not_called()

    def test_invalid_origin_still_wins_before_generic_agent_rejection(self) -> None:
        result = invoke_capability_provider(
            storage_provider=object(),
            home=Path("/must/not/be/resolved"),
            caller_plugin_id=" padded caller ",
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            command_origin="plugin.runtime",
            payload=object(),
            provider_id=" padded provider ",
        )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertIn("not allowed from origin plugin.runtime", result.invocation_reason)
        self.assertNotEqual(result.invocation_reason, GENERIC_AGENT_RUN_UNSUPPORTED_REASON)


if __name__ == "__main__":
    unittest.main()
