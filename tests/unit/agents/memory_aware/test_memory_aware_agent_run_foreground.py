from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch, sentinel

import branespace.app.services.agents.runs.memory_aware.commands as commands_module
import branespace.app.services.agents.runs.memory_aware.foreground as foreground_module
from branespace.app.services.agents.runs.memory_aware.dtos import (
    MemoryAwareAgentRunProfilePlan,
)
from branespace.app.services.agents.runs.memory_aware.foreground import (
    grant_memory_aware_agent_run_recall_authority_in_foreground,
    invoke_memory_aware_agent_run_in_foreground_from_local_operator,
)
from branespace.kernel.services.commands import CommandPolicy

APP_HOME = Path("/tmp/memory-aware-foreground-home")
SOURCE_ROOT = Path("/tmp/memory-aware-foreground-plugins")
AGENT_PROVIDER_ID = "agent.provider.primary"
MODEL_PROVIDER_ID = "model.provider.primary"
MODEL_ID = "model.primary"


def _invocation_arguments(request_payload: object) -> dict[str, Any]:
    return dict(
        home=APP_HOME,
        request_payload=request_payload,
        profile_plan=MemoryAwareAgentRunProfilePlan(),
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_id=MODEL_ID,
        plugin_source_roots=(SOURCE_ROOT,),
    )


def _grant_arguments() -> dict[str, Any]:
    return dict(
        profile_plan=MemoryAwareAgentRunProfilePlan(),
        memory_provider_id="memory.provider.primary",
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_id=MODEL_ID,
        plugin_source_roots=(SOURCE_ROOT,),
    )


class MemoryAwareAgentRunForegroundTests(unittest.TestCase):
    def test_denied_invoke_never_loads_or_starts_plugin_runtime(self) -> None:
        denied_policy = CommandPolicy(descriptors=())
        with (
            patch.object(commands_module, "AGENT_RUN_COMMAND_POLICY", denied_policy),
            patch.object(foreground_module, "load_and_mount_plugin_runtime") as loader,
        ):
            result = invoke_memory_aware_agent_run_in_foreground_from_local_operator(
                storage_provider=sentinel.storage,
                memory_native_vector_layouts=sentinel.layouts,
                **_invocation_arguments(object()),
            )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertFalse(result.command_allowed)
        loader.assert_not_called()

    def test_authority_shutdown_failure_preserves_unknown_outcome(self):
        from branespace.app.services.memory.operation_authority.authority_commands import (
            MemoryOperationAuthorityOutcomeUnknown,
        )

        class FailedStop(_Runtime):
            async def stop(self):
                await super().stop()
                raise RuntimeError("private shutdown detail")

        for command_fails in (False, True):
            runtime = FailedStop()
            command = Mock(return_value=sentinel.result)
            if command_fails:
                command.side_effect = MemoryOperationAuthorityOutcomeUnknown(
                    "Memory operation authority grant outcome is unknown."
                )
            with (
                self.subTest(command_fails=command_fails),
                patch.object(
                    foreground_module, "load_and_mount_plugin_runtime", return_value=runtime
                ),
                patch.object(
                    foreground_module, "grant_memory_aware_agent_run_recall_authority", command
                ),
            ):
                with self.assertRaisesRegex(
                    MemoryOperationAuthorityOutcomeUnknown,
                    "Memory operation authority grant outcome is unknown",
                ) as raised:
                    grant_memory_aware_agent_run_recall_authority_in_foreground(
                        home=APP_HOME,
                        storage_provider=sentinel.storage,
                        **_grant_arguments(),
                    )
                self.assertNotIn("private", str(raised.exception))
            self.assertEqual((runtime.start_count, runtime.stop_count), (1, 1))
            self.assertEqual(command.call_count, 1)


class _Runtime:
    def __init__(self) -> None:
        self.start_count = 0
        self.stop_count = 0

    async def start(self) -> None:
        self.start_count += 1

    async def stop(self) -> None:
        self.stop_count += 1


if __name__ == "__main__":
    unittest.main()
