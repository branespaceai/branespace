from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import Mock, patch, sentinel

import branespace.app.services.agents.runs.memory_aware.commands as commands_module
import branespace.app.services.agents.runs.memory_aware.foreground as foreground_module
from branespace.app.services.agents.runs.core.dtos import AgentRunInvocationResult
from branespace.app.services.agents.runs.memory_aware.dtos import (
    MemoryAwareAgentRunProfilePlan,
)
from branespace.app.services.agents.runs.memory_aware.foreground import (
    grant_memory_aware_agent_run_recall_authority_in_foreground,
    invoke_memory_aware_agent_run_in_foreground_from_local_operator,
)
from branespace.app.services.memory.operation_authority.authority_commands import (
    MemoryOperationAuthorityCommandError,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.commands import CommandPolicy

APP_HOME = Path("/tmp/memory-aware-foreground-home")
SOURCE_ROOT = Path("/tmp/memory-aware-foreground-plugins")
AGENT_PROVIDER_ID = "agent.provider.primary"
MODEL_PROVIDER_ID = "model.provider.primary"
MODEL_ID = "model.primary"


class MemoryAwareAgentRunForegroundTests(unittest.TestCase):
    def test_invoke_requires_supplied_storage_before_admission(self) -> None:
        arguments = dict(
            home=APP_HOME,
            request_payload=object(),
            profile_plan=MemoryAwareAgentRunProfilePlan(),
            agent_provider_id=AGENT_PROVIDER_ID,
            model_provider_id=MODEL_PROVIDER_ID,
            model_id=MODEL_ID,
            plugin_source_roots=(SOURCE_ROOT,),
        )
        for storage_arguments in ({}, {"storage_provider": None}):
            with (
                self.subTest(storage_arguments=storage_arguments),
                patch.object(
                    foreground_module,
                    "_admit_memory_aware_agent_run_command",
                    return_value=invocation_result(),
                ) as admit,
                patch.object(foreground_module, "load_and_mount_plugin_runtime") as loader,
            ):
                with self.assertRaises(TypeError):
                    invoke_memory_aware_agent_run_in_foreground_from_local_operator(
                        **arguments, **storage_arguments
                    )
                admit.assert_not_called()
                loader.assert_not_called()

    def test_denied_invoke_never_loads_or_starts_plugin_runtime(self) -> None:
        denied_policy = CommandPolicy(descriptors=())
        with (
            patch.object(commands_module, "AGENT_RUN_COMMAND_POLICY", denied_policy),
            patch.object(foreground_module, "load_and_mount_plugin_runtime") as loader,
        ):
            result = invoke_memory_aware_agent_run_in_foreground_from_local_operator(
                storage_provider=sentinel.storage,
                memory_native_vector_layouts=sentinel.layouts,
                home=APP_HOME,
                request_payload=object(),
                profile_plan=MemoryAwareAgentRunProfilePlan(),
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
                plugin_source_roots=(SOURCE_ROOT,),
            )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertFalse(result.command_allowed)
        loader.assert_not_called()

    def test_invoke_starts_one_runtime_passes_exact_identity_and_always_stops(self) -> None:
        runtime = _Runtime()
        expected = invocation_result()
        with (
            patch.object(
                foreground_module,
                "load_and_mount_plugin_runtime",
                return_value=runtime,
            ) as loader,
            patch.object(
                foreground_module,
                "invoke_memory_aware_agent_run_from_local_operator",
                return_value=expected,
            ) as invoke,
        ):
            result = invoke_memory_aware_agent_run_in_foreground_from_local_operator(
                storage_provider=sentinel.storage,
                memory_native_vector_layouts=sentinel.layouts,
                native_stats_repository=sentinel.statistics,
                home=APP_HOME,
                request_payload={"schema_version": 1, "goal": [{"type": "text", "text": "x"}]},
                profile_plan=MemoryAwareAgentRunProfilePlan(),
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
                plugin_source_roots=(SOURCE_ROOT,),
            )

        self.assertIs(result, expected)
        self.assertEqual((runtime.start_count, runtime.stop_count), (1, 1))
        loader.assert_called_once_with(
            storage_provider=sentinel.storage,
            memory_native_vector_layouts=sentinel.layouts,
            home=APP_HOME,
            plugin_source_roots=(SOURCE_ROOT,),
        )
        self.assertIs(invoke.call_args.kwargs["mounted_runtime"], runtime)
        self.assertIs(invoke.call_args.kwargs["native_stats_repository"], sentinel.statistics)
        self.assertEqual(invoke.call_args.kwargs["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)

    def test_invoke_failure_still_stops_the_started_runtime(self) -> None:
        runtime = _Runtime()
        with (
            patch.object(
                foreground_module,
                "load_and_mount_plugin_runtime",
                return_value=runtime,
            ) as loader,
            patch.object(
                foreground_module,
                "invoke_memory_aware_agent_run_from_local_operator",
                side_effect=RuntimeError("private failure"),
            ),
            self.assertRaises(RuntimeError),
        ):
            invoke_memory_aware_agent_run_in_foreground_from_local_operator(
                storage_provider=sentinel.storage,
                home=APP_HOME,
                request_payload={"schema_version": 1, "goal": [{"type": "text", "text": "x"}]},
                profile_plan=MemoryAwareAgentRunProfilePlan(),
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
                plugin_source_roots=(SOURCE_ROOT,),
            )

        loader.assert_called_once_with(
            storage_provider=sentinel.storage,
            memory_native_vector_layouts=None,
            home=APP_HOME,
            plugin_source_roots=(SOURCE_ROOT,),
        )
        self.assertEqual((runtime.start_count, runtime.stop_count), (1, 1))

    def test_denied_authority_never_loads_or_starts_plugin_runtime(self) -> None:
        with (
            patch.object(foreground_module, "load_and_mount_plugin_runtime") as loader,
            self.assertRaises(MemoryOperationAuthorityCommandError),
        ):
            grant_memory_aware_agent_run_recall_authority_in_foreground(
                storage_provider=sentinel.storage,
                home=APP_HOME,
                profile_plan=MemoryAwareAgentRunProfilePlan(),
                memory_provider_id="memory.provider.primary",
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
                plugin_source_roots=(SOURCE_ROOT,),
                actor_id=" padded actor ",
            )

        loader.assert_not_called()

    def test_authority_starts_one_runtime_passes_exact_identity_and_stops(self) -> None:
        runtime = _Runtime()
        command = Mock(return_value=sentinel.result)
        with (
            patch.object(
                foreground_module,
                "load_and_mount_plugin_runtime",
                return_value=runtime,
            ),
            patch.object(
                foreground_module,
                "grant_memory_aware_agent_run_recall_authority",
                command,
            ),
        ):
            result = grant_memory_aware_agent_run_recall_authority_in_foreground(
                storage_provider=sentinel.storage,
                home=APP_HOME,
                profile_plan=MemoryAwareAgentRunProfilePlan(),
                memory_provider_id="memory.provider.primary",
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
                plugin_source_roots=(SOURCE_ROOT,),
                actor_id="local-user",
            )

        self.assertIs(result, sentinel.result)
        self.assertEqual((runtime.start_count, runtime.stop_count), (1, 1))
        self.assertIs(command.call_args.kwargs["mounted_runtime"], runtime)
        self.assertEqual(command.call_args.kwargs["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(command.call_args.kwargs["plugin_source_roots"], (SOURCE_ROOT,))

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
                        profile_plan=MemoryAwareAgentRunProfilePlan(),
                        memory_provider_id="memory.provider.primary",
                        agent_provider_id=AGENT_PROVIDER_ID,
                        model_provider_id=MODEL_PROVIDER_ID,
                        model_id=MODEL_ID,
                        plugin_source_roots=(SOURCE_ROOT,),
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


def invocation_result() -> AgentRunInvocationResult:
    return AgentRunInvocationResult(
        app_home=APP_HOME,
        command_name="kernel.agent_runs.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        command_allowed=True,
        command_reason="command origin allowed.",
        initiator_kind="local_operator",
        initiator_id="local.node.operator",
        caller_plugin_id=None,
        requested_agent_provider_id=AGENT_PROVIDER_ID,
        requested_model_provider_id=MODEL_PROVIDER_ID,
        selected_model_id=MODEL_ID,
        invocation_state="succeeded",
        invocation_reason="agent run completed.",
    )


if __name__ == "__main__":
    unittest.main()
